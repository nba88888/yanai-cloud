"""第五阶段补充测试：六类记忆、删除后停止检索/注入、并发写入、越权、敏感授权、付费授权边界。

上游依旧是本地 stub（真实 HTTP/SSE），不调用任何厂商付费接口。
"""

import json
import threading

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.memory import service as memory_service
from app.memory.extractor import CATEGORY_LABEL, extract_candidates
from app.models import Memory, MemoryAudit
from tests import stub_provider

PORT = 8901


@pytest.fixture(scope="module")
def stub():
    server = stub_provider.start(PORT)
    yield server
    server.shutdown()


@pytest.fixture()
def model_env(monkeypatch, stub):
    """两个厂商都指向本地 stub：groq 免费档、openai 付费档。"""
    base = f"http://127.0.0.1:{PORT}/v1"
    for provider, key in (("OPENAI", "stub-key-openai"), ("GROQ", "stub-key-groq")):
        monkeypatch.setenv(f"{provider}_API_KEY", key)
        monkeypatch.setenv(f"{provider}_BASE_URL", base)
    for absent in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "DEEPSEEK_API_KEY",
                   "MOONSHOT_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(absent, raising=False)
    for p in ("ANTHROPIC", "GEMINI", "DEEPSEEK", "MOONSHOT", "OPENROUTER"):
        monkeypatch.delenv(f"{p}_BASE_URL", raising=False)
    stub_provider.LAST_REQUESTS.clear()
    stub_provider.FAIL_MODELS.clear()
    yield stub
    stub_provider.FAIL_MODELS.clear()


def _conv(user, title="记忆"):
    return user["client"].post("/api/v1/conversations", json={"title": title}, headers=user["w"]).json()["id"]


def _say(user, cid, content):
    return user["client"].post(f"/api/v1/conversations/{cid}/messages", json={"content": content},
                               headers=user["w"]).json()


def _chat(user, cid, content, **extra):
    payload = {"conversation_id": cid, "content": content, "model_slug": "groq/llama-3-3-70b", **extra}
    with user["client"].stream("POST", "/api/v1/chat/stream", json=payload, headers=user["w"]) as res:
        assert res.status_code == 200, res.read()
        return [json.loads(l[6:]) for l in res.iter_lines() if l.startswith("data: ")]


# ---------------- 六类记忆 ----------------

@pytest.mark.parametrize("category,cue_text", [
    ("core", "我叫李澄，做产品的。"),
    ("preference", "我喜欢简洁的回答。"),
    ("project", "我在做盐AI这个项目。"),
    ("experience", "上次我们讨论过记忆注入。"),
    ("knowledge", "结论是向量检索比关键词更费资源。"),
    ("task", "明天要完成第五阶段验收。"),
])
def test_each_of_six_categories_is_extracted(category, cue_text):
    cands = extract_candidates(cue_text)
    assert cands, f"{category} 类型的线索应该能抽出来"
    assert cands[0].category == category
    assert category in CATEGORY_LABEL


def test_all_six_categories_persist_and_filter(user_factory, db_session):
    user = user_factory()
    for category in CATEGORY_LABEL:
        res = user["client"].post("/api/v1/memory", json={
            "category": category, "title": f"{category}-标题", "content": f"{category}-内容",
        }, headers=user["w"])
        assert res.status_code == 201, res.text
    listed = user["client"].get("/api/v1/memory?limit=100").json()
    assert listed["total"] == 6
    assert set(listed["counts_by_category"]) == set(CATEGORY_LABEL)
    for category in CATEGORY_LABEL:
        only = user["client"].get(f"/api/v1/memory?category={category}").json()
        assert [m["category"] for m in only["memories"]] == [category]
    # 非法类别被 schema 拒绝
    assert user["client"].post("/api/v1/memory", json={
        "category": "unknown", "title": "t", "content": "c"}, headers=user["w"]).status_code == 422


# ---------------- 删除后真正停止检索与注入 ----------------

def test_deleted_memory_stops_retrieval_and_injection(user_factory, db_session, model_env, stub):
    user = user_factory()
    cid = _conv(user)
    created = _say(user, cid, "我喜欢用极光蓝的主题配色。")["memories"][0]
    assert user["client"].get("/api/v1/memory/retrieve?q=主题配色").json()["memory_count"] == 1

    events = _chat(user, cid, "主题配色用极光蓝还是别的？")
    assert [e for e in events if e["type"] == "meta"][0]["memory_used"], "删除前应当注入这条记忆"
    assert "极光蓝" in stub_provider.LAST_REQUESTS[-1]["messages"][0]["content"]

    assert user["client"].delete(f"/api/v1/memory/{created['id']}", headers=user["w"]).status_code == 200
    assert user["client"].get("/api/v1/memory/retrieve?q=主题配色").json()["memory_count"] == 0

    events = _chat(user, cid, "主题配色用极光蓝还是别的？")
    meta = [e for e in events if e["type"] == "meta"][0]
    assert meta["memory_used"] == [] and meta["memory_injected_chars"] == 0
    assert "极光蓝" not in stub_provider.LAST_REQUESTS[-1]["messages"][0]["content"]

    db_session.expire_all()
    assert db_session.execute(select(Memory).where(Memory.user_id == user["id"])).scalars().all() == []


def test_rejected_sensitive_memory_never_reaches_model(user_factory, model_env, stub):
    user = user_factory()
    cid = _conv(user)
    mem = _say(user, cid, "我的手机号13812345678，记住。")["memories"][0]
    assert mem["status"] == "pending_consent"
    user["client"].post(f"/api/v1/memory/{mem['id']}/reject", headers=user["w"])

    _chat(user, cid, "我的手机号是多少？")
    assert "13812345678" not in stub_provider.LAST_REQUESTS[-1]["messages"][0]["content"]


def test_model_reply_does_not_become_user_memory(user_factory, model_env, stub):
    """模型自己说“我是 stub 模型”不能变成用户的长期记忆。"""
    user = user_factory()
    cid = _conv(user)
    events = _chat(user, cid, "随便聊聊今天天气如何")
    assert any(e["type"] == "delta" for e in events)
    listed = user["client"].get("/api/v1/memory?status=all").json()
    assert listed["total"] == 0, f"模型回复不应生成记忆：{listed['memories']}"


# ---------------- 并发写入 ----------------

def test_concurrent_identical_utterances_merge_to_single_row(user_factory, engine):
    user = user_factory()
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    candidate = extract_candidates("我喜欢简洁直接的回答风格。")[0]
    actions: list[str] = []
    errors: list[str] = []

    def worker():
        db = Session()
        try:
            action, _ = memory_service.save_candidate(db, user["id"], candidate)
            actions.append(action)
        except Exception as exc:  # noqa: BLE001
            errors.append(type(exc).__name__)
        finally:
            db.close()

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    db = Session()
    try:
        rows = db.execute(select(Memory).where(Memory.user_id == user["id"])).scalars().all()
    finally:
        db.close()
    assert len(rows) == 1, f"并发写同一句话只能落一条（实际 {len(rows)} 条）"
    assert rows[0].merged_count >= 1
    assert actions.count("created") == 1


def test_concurrent_retrieval_does_not_error(user_factory, engine):
    """多个请求同时检索同一份记忆：不能报错，也不能互相把命中计数写坏。"""
    user = user_factory()
    user["client"].post("/api/v1/memory", json={
        "category": "preference", "title": "并发", "content": "用户喜欢并行检索"}, headers=user["w"])
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    hits: list[int] = []
    errors: list[str] = []

    def worker():
        db = Session()
        try:
            rows = memory_service.retrieve(db, user["id"], "并行检索")
            hits.append(len(rows))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{type(exc).__name__}: {exc}")
        finally:
            db.close()

    threads = [threading.Thread(target=worker) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert hits and all(h == 1 for h in hits)
    db = Session()
    try:
        row = db.execute(select(Memory).where(Memory.user_id == user["id"])).scalars().one()
        assert row.retrieval_count >= 5, "并发检索的命中次数不能丢"
    finally:
        db.close()


# ---------------- 越权与数据隔离 ----------------

def test_cross_account_cannot_approve_reject_merge_or_delete(user_factory, db_session):
    a = user_factory()
    b = user_factory()
    cid = _conv(a)
    mem = _say(a, cid, "我的手机号13900001111，记一下。")["memories"][0]  # pending_consent
    b_mem = b["client"].post("/api/v1/memory", json={
        "category": "core", "title": "b 的记忆", "content": "b 自己的东西"}, headers=b["w"]).json()

    assert b["client"].post(f"/api/v1/memory/{mem['id']}/approve", headers=b["w"]).status_code == 404
    assert b["client"].post(f"/api/v1/memory/{mem['id']}/reject", headers=b["w"]).status_code == 404
    assert b["client"].post("/api/v1/memory/merge",
                            json={"ids": [b_mem["id"], mem["id"]], "target_id": b_mem["id"]},
                            headers=b["w"]).status_code == 404
    # a 的敏感记忆不能被 b 的合并动作删掉
    db_session.expire_all()
    assert db_session.get(Memory, mem["id"]) is not None
    assert db_session.get(Memory, b_mem["id"]) is not None
    # b 的审计里不能出现 a 的记忆
    audit_b = b["client"].get("/api/v1/memory/audit").json()
    assert all(item["memory_id"] != mem["id"] for item in audit_b)


def test_audit_is_scoped_and_records_delete(user_factory, db_session):
    user = user_factory()
    mem = user["client"].post("/api/v1/memory", json={
        "category": "task", "title": "待办", "content": "写测试"}, headers=user["w"]).json()
    user["client"].delete(f"/api/v1/memory/{mem['id']}", headers=user["w"])
    actions = [a["action"] for a in user["client"].get("/api/v1/memory/audit").json()]
    assert "manual_created" in actions and "deleted" in actions
    db_session.expire_all()
    rows = db_session.execute(select(MemoryAudit).where(MemoryAudit.memory_id == mem["id"])).scalars().all()
    assert rows and rows[-1].action == "deleted"


# ---------------- 敏感授权不能被合并绕过 ----------------

def test_merge_pending_consent_requires_approval_first(user_factory, db_session):
    user = user_factory()
    cid = _conv(user)
    sensitive = _say(user, cid, "我的手机号13800002222，记一下。")["memories"][0]
    normal = user["client"].post("/api/v1/memory", json={
        "category": "core", "title": "普通记忆", "content": "普通内容"}, headers=user["w"]).json()

    blocked = user["client"].post("/api/v1/memory/merge",
                                  json={"ids": [normal["id"], sensitive["id"]], "target_id": normal["id"]},
                                  headers=user["w"])
    assert blocked.status_code == 409
    assert "待授权" in blocked.json()["detail"]
    db_session.expire_all()
    assert db_session.get(Memory, sensitive["id"]) is not None
    assert "13800002222" not in db_session.get(Memory, normal["id"]).content

    user["client"].post(f"/api/v1/memory/{sensitive['id']}/approve", headers=user["w"])
    merged = user["client"].post("/api/v1/memory/merge",
                                 json={"ids": [normal["id"], sensitive["id"]], "target_id": normal["id"]},
                                 headers=user["w"])
    assert merged.status_code == 200
    assert "13800002222" in merged.json()["content"]


def test_merge_keeps_content_across_categories(user_factory):
    user = user_factory()
    a = user["client"].post("/api/v1/memory", json={
        "category": "core", "title": "甲", "content": "甲的内容"}, headers=user["w"]).json()
    b = user["client"].post("/api/v1/memory", json={
        "category": "task", "title": "乙", "content": "乙的内容"}, headers=user["w"]).json()
    merged = user["client"].post("/api/v1/memory/merge",
                                 json={"ids": [a["id"], b["id"]], "target_id": a["id"]},
                                 headers=user["w"]).json()
    assert "甲的内容" in merged["content"] and "乙的内容" in merged["content"]
    assert merged["category"] == "core"
    assert merged["importance"] >= 3


# ---------------- 付费授权边界 ----------------

def test_free_model_failure_never_switches_to_paid_without_confirm(user_factory, db_session, model_env):
    stub_provider.FAIL_MODELS.add("llama-3.3-70b-versatile")  # 免费模型全失败
    user = user_factory()
    cid = _conv(user)
    events = _chat(user, cid, "免费模型失败时不能偷偷用付费模型")
    assert any(e["type"] == "error" for e in events)
    models_called = [r.get("model") for r in stub_provider.LAST_REQUESTS]
    # 允许对免费模型本身重试，但绝不允许把请求打到付费模型上
    assert set(models_called) == {"llama-3.3-70b-versatile"}, f"不得调用付费模型，实际调用：{models_called}"

    db_session.expire_all()
    rows = db_session.execute(select(Memory).where(Memory.user_id == user["id"])).scalars().all()
    assert rows == [], "模型失败不应写入任何记忆"


def test_free_model_failure_may_use_paid_only_after_explicit_confirm(user_factory, model_env):
    stub_provider.FAIL_MODELS.add("llama-3.3-70b-versatile")
    user = user_factory()
    cid = _conv(user)
    events = _chat(user, cid, "这次我接受付费，可以切到付费模型", confirm_paid=True)
    models_called = [r.get("model") for r in stub_provider.LAST_REQUESTS]
    # stub 里 gpt-4o-mini 固定失败，但“请求确实发到了付费模型”就证明授权规则放行了
    assert "gpt-4o-mini" in models_called, f"确认付费后允许切到付费模型，实际调用：{models_called}"
    assert any(e["type"] in ("error", "warning") for e in events)


def test_openrouter_auto_counts_as_paid(user_factory, model_env, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "stub-key-openrouter")
    monkeypatch.setenv("OPENROUTER_BASE_URL", f"http://127.0.0.1:{PORT}/v1")
    user = user_factory()
    cid = _conv(user)
    res = user["client"].post("/api/v1/chat/stream",
                              json={"conversation_id": cid, "content": "自动路由",
                                    "model_slug": "openrouter/auto"}, headers=user["w"])
    assert res.status_code == 402
    assert res.json()["detail"]["type"] == "payment_required"
    assert stub_provider.LAST_REQUESTS == [], "未确认时不能发起任何请求"


def test_paid_estimate_includes_memory_budget(user_factory, model_env, tmp_path, monkeypatch):
    pricing = tmp_path / "pricing.json"
    pricing.write_text(json.dumps({"openai/gpt-4o": {"input_usd_per_1m": 2.5, "output_usd_per_1m": 10.0,
                                                     "source": "测试价目"}}), encoding="utf-8")
    monkeypatch.setenv("MODEL_PRICING_FILE", str(pricing))
    user = user_factory()
    user["client"].patch("/api/v1/memory/settings", json={"max_inject_chars": 4000}, headers=user["w"])
    cid = _conv(user)
    small = user["client"].post("/api/v1/chat/stream",
                                json={"conversation_id": cid, "content": "短问题", "model_slug": "openai/gpt-4o"},
                                headers=user["w"]).json()["detail"]["estimate"]
    assert small["available"] is True
    # 预估按记忆注入上限计，tokens 至少覆盖 4000 字符的记忆预算
    assert small["input_tokens"] >= int(4000 / 1.8)


# ---------------- 持久化与异常 ----------------

def test_memory_persists_in_database_not_memory_cache(user_factory, db_session):
    user = user_factory()
    created = user["client"].post("/api/v1/memory", json={
        "category": "knowledge", "title": "持久化", "content": "写入后必须能从 PostgreSQL 读回"}, headers=user["w"]).json()
    db_session.expire_all()
    row = db_session.get(Memory, created["id"])
    assert row is not None and row.content == "写入后必须能从 PostgreSQL 读回"
    assert row.user_id == user["id"] and row.source_type == "manual"
    # 新开会话（模拟进程重启后的读取）仍能读到
    Session = sessionmaker(bind=db_session.get_bind())
    other = Session()
    try:
        again = other.get(Memory, created["id"])
        assert again is not None and again.status == "active"
    finally:
        other.close()


def test_model_failure_keeps_existing_memories_intact(user_factory, db_session, model_env):
    stub_provider.FAIL_MODELS.add("llama-3.3-70b-versatile")
    user = user_factory()
    user["client"].post("/api/v1/memory", json={
        "category": "core", "title": "已有", "content": "已有记忆不能被失败调用破坏"}, headers=user["w"])
    cid = _conv(user)
    _chat(user, cid, "触发一次失败")
    listed = user["client"].get("/api/v1/memory").json()
    assert listed["total"] == 1
    assert listed["memories"][0]["content"] == "已有记忆不能被失败调用破坏"
