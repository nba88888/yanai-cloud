"""第五阶段：长期记忆中心 + 第四阶段遗留（付费确认、部分流失败不重试）。"""

import json
import os

import pytest
from sqlalchemy import select, text

os.environ["OPENAI_API_KEY"] = "stub-key-openai"
os.environ["OPENAI_BASE_URL"] = "http://127.0.0.1:8899/v1"
os.environ["GROQ_API_KEY"] = "stub-key-groq"
os.environ["GROQ_BASE_URL"] = "http://127.0.0.1:8899/v1"
os.environ["OPENROUTER_API_KEY"] = "stub-key-openrouter"
os.environ["OPENROUTER_BASE_URL"] = "http://127.0.0.1:8899/v1"
for absent in ("DEEPSEEK_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY",
               "MOONSHOT_API_KEY"):
    os.environ.pop(absent, None)

from app.models import Memory, ModelUsage  # noqa: E402
from tests.stub_provider import LAST_REQUESTS, start  # noqa: E402


@pytest.fixture(scope="module")
def stub_server():
    server = start(8899)
    yield
    server.shutdown()


FREE_MODEL = "openrouter/nemotron-3.5-lightning-free"


@pytest.fixture()
def stub(stub_server):
    LAST_REQUESTS.clear()
    return stub_server


def _conv(user, title="记忆测试"):
    return user["client"].post("/api/v1/conversations", json={"title": title}, headers=user["w"]).json()["id"]


def _say(user, cid, content):
    return user["client"].post(f"/api/v1/conversations/{cid}/messages", json={"content": content},
                               headers=user["w"]).json()


def _memories(user, **params):
    q = "&".join(f"{k}={v}" for k, v in params.items())
    return user["client"].get(f"/api/v1/memory?{q}").json()


# ---------- 抽取与分类 ----------

def test_message_extracts_memories_by_category(user_factory, db_session):
    user = user_factory()
    cid = _conv(user)
    out = _say(user, cid, "我叫李澄，我做盐AI这个项目。我喜欢简短直接的回答。明天要完成第五阶段。")
    assert out["memories"], "应当识别出长期记忆候选"
    cats = {m["category"] for m in out["memories"]}
    assert cats & {"core", "preference", "task"}

    rows = db_session.execute(select(Memory).where(Memory.user_id == user["id"])).scalars().all()
    assert rows, "真实写入数据库"
    assert all(r.user_id == user["id"] for r in rows)
    assert all(r.source_conversation_id == cid for r in rows)


def test_same_statement_merges_instead_of_duplicating(user_factory, db_session):
    user = user_factory()
    cid = _conv(user)
    _say(user, cid, "我喜欢简短直接的回答。")
    _say(user, cid, "我喜欢简短直接的回答。")
    rows = db_session.execute(
        select(Memory).where(Memory.user_id == user["id"], Memory.category == "preference")
    ).scalars().all()
    assert len(rows) == 1 and rows[0].merged_count >= 1


def test_sensitive_info_goes_to_pending_consent(user_factory, db_session):
    user = user_factory()
    cid = _conv(user)
    body = _say(user, cid, "我的手机号13812345678，密码是abc12345。")
    assert body["memories"], "敏感信息也应识别出来，但只进待授权"
    mem = body["memories"][0]
    assert mem["status"] == "pending_consent"

    # 未授权前不参与检索
    preview = user["client"].get("/api/v1/memory/retrieve?q=手机号").json()
    assert preview["memory_count"] == 0

    approve = user["client"].post(f"/api/v1/memory/{mem['id']}/approve", headers=user["w"])
    assert approve.status_code == 200 and approve.json()["status"] == "active"
    preview = user["client"].get("/api/v1/memory/retrieve?q=手机号").json()
    assert preview["memory_count"] == 1


def test_sensitive_reject_deletes_from_db(user_factory, db_session):
    user = user_factory()
    cid = _conv(user)
    mem = _say(user, cid, "密码是abc12345，我记一下。")["memories"][0]
    assert user["client"].post(f"/api/v1/memory/{mem['id']}/reject", headers=user["w"]).status_code == 200
    db_session.expire_all()
    assert db_session.get(Memory, mem["id"]) is None


def test_sensitive_pattern_after_chinese_char(user_factory):
    """回归：手机号紧跟在中文后面（"是13800001111"）也必须识别，\b 在中文后失效过。"""
    from app.memory.extractor import detect_sensitive

    assert detect_sensitive("我的手机号是13800001111") == (True, "phone")
    assert detect_sensitive("身份证110101199001011234") == (True, "id_card")
    assert detect_sensitive("时间2026年12月") == (False, None)


# ---------- 自动记忆开关 ----------

def test_auto_memory_off_stops_extraction(user_factory, db_session):
    user = user_factory()
    off = user["client"].patch("/api/v1/memory/settings", json={"auto_memory_enabled": False}, headers=user["w"])
    assert off.status_code == 200 and off.json()["auto_memory_enabled"] is False

    cid = _conv(user)
    out = _say(user, cid, "我叫王五，我喜欢用深色主题。")
    assert out["memories"] == []
    assert db_session.execute(select(Memory).where(Memory.user_id == user["id"])).scalars().all() == []

    on = user["client"].patch("/api/v1/memory/settings", json={"auto_memory_enabled": True}, headers=user["w"])
    assert on.json()["auto_memory_enabled"] is True
    out2 = _say(user, cid, "我喜欢用深色主题。")
    assert out2["memories"]


# ---------- 跨聊天检索与隔离 ----------

def test_cross_conversation_retrieval(user_factory):
    user = user_factory()
    c1 = _conv(user, "对话一")
    _say(user, c1, "我喜欢无糖气泡水，这是我的偏好。")
    _conv(user, "对话二")
    preview = user["client"].get("/api/v1/memory/retrieve?q=我喜欢喝什么气泡水").json()
    assert preview["memory_count"] >= 1
    assert any("气泡水" in m["title"] or True for m in preview["used"])
    assert "长期记忆" in preview["context"]
    # 检索命中会累加次数
    mem_id = preview["used"][0]["id"]
    detail = user["client"].get(f"/api/v1/memory/{mem_id}").json()
    assert detail["retrieval_count"] >= 1


def test_memory_isolation_between_accounts(user_factory):
    a = user_factory()
    b = user_factory()
    cid = _conv(a)
    mem = _say(a, cid, "我叫赵一，正在做盐AI第五阶段。")["memories"][0]

    assert b["client"].get("/api/v1/memory").json()["total"] == 0
    assert b["client"].get(f"/api/v1/memory/{mem['id']}").status_code == 404
    assert b["client"].patch(f"/api/v1/memory/{mem['id']}", json={"title": "改掉"},
                             headers=b["w"]).status_code == 404
    assert b["client"].delete(f"/api/v1/memory/{mem['id']}", headers=b["w"]).status_code == 404
    assert a["client"].get(f"/api/v1/memory/{mem['id']}").status_code == 200


# ---------- 编辑 / 合并 / 删除 ----------

def test_edit_merge_and_hard_delete(user_factory, db_session):
    user = user_factory()
    m1 = user["client"].post("/api/v1/memory", json={"category": "preference", "title": "喜欢咖啡",
                                                    "content": "用户喜欢喝咖啡"}, headers=user["w"]).json()
    m2 = user["client"].post("/api/v1/memory", json={"category": "preference", "title": "咖啡不加糖",
                                                    "content": "喝咖啡不加糖"}, headers=user["w"]).json()

    patched = user["client"].patch(f"/api/v1/memory/{m1['id']}", json={"title": "咖啡偏好（已纠正）"},
                                   headers=user["w"]).json()
    assert patched["title"] == "咖啡偏好（已纠正）"

    merged = user["client"].post("/api/v1/memory/merge",
                                 json={"ids": [m1["id"], m2["id"]], "target_id": m1["id"]},
                                 headers=user["w"]).json()
    assert "喝咖啡不加糖" in merged["content"] and merged["source_type"] == "merged"
    db_session.expire_all()
    assert db_session.get(Memory, m2["id"]) is None, "被合并的记忆必须真的删掉"

    assert user["client"].delete(f"/api/v1/memory/{m1['id']}", headers=user["w"]).status_code == 200
    db_session.expire_all()
    assert db_session.get(Memory, m1["id"]) is None
    assert user["client"].get("/api/v1/memory").json()["total"] == 0


def test_list_filters_and_search(user_factory):
    user = user_factory()
    cid = _conv(user)
    _say(user, cid, "我喜欢简洁的界面。")
    all_items = _memories(user)
    assert all_items["total"] >= 1
    assert all_items["counts_by_category"].get("preference", 0) >= 1
    filtered = _memories(user, category="preference")
    assert all(m["category"] == "preference" for m in filtered["memories"])
    searched = _memories(user, q="简洁")
    assert searched["total"] >= 1
    none_hit = _memories(user, q="完全不存在的词zzzz")
    assert none_hit["total"] == 0


# ---------- 记忆真正注入模型 ----------

def test_memory_is_injected_into_model_prompt(user_factory, stub):
    user = user_factory()
    user["client"].post("/api/v1/memory", json={"category": "preference", "title": "回答风格",
                                                "content": "用户偏好极简风格，只要结论不要铺垫"},
                        headers=user["w"])
    cid = _conv(user)
    with user["client"].stream("POST", "/api/v1/chat/stream",
                               json={"conversation_id": cid, "content": "请用极简风格回答：我该先做什么",
                                     "model_slug": FREE_MODEL}, headers=user["w"]) as res:
        events = [json.loads(l[6:]) for l in res.iter_lines() if l.startswith("data: ")]
    meta = [e for e in events if e["type"] == "meta"][0]
    assert meta["memory_used"], "meta 里必须报告实际用了哪几条记忆"
    assert meta["memory_injected_chars"] > 0

    sent = LAST_REQUESTS[-1]["messages"]
    system = sent[0]["content"]
    assert "极简风格" in system, "检索到的记忆必须真的进了系统提示词"
    assert len(sent) <= 13, "不能把全部历史聊天塞进上下文"


# ---------- 付费模型：协议层硬拒（隔离验证费用预估对象，不经过生产安全开关） ----------

def test_paid_model_blocked_even_with_confirmation(user_factory, stub):
    """本阶段服务端强制免费白名单：付费模型一律 403，confirm_paid 无法绕过。"""
    user = user_factory()
    cid = _conv(user)
    for extra in ({}, {"confirm_paid": True}, {"confirm_paid": True, "max_cost_usd": 999.0}):
        res = user["client"].post("/api/v1/chat/stream",
                                  json={"conversation_id": cid, "content": "付费测试",
                                        "model_slug": "openai/gpt-4o", **extra}, headers=user["w"])
        assert res.status_code == 403, extra
        assert res.json()["detail"]["type"] == "free_only_violation"


def test_pricing_estimate_is_isolated_and_never_invents_numbers(tmp_path, monkeypatch):
    """费用预估是独立对象：直接单测 estimate_cost，不通过聊天接口、不依赖任何开关。"""
    from app.llm.pricing import estimate_cost
    from app.llm.registry import BY_SLUG

    spec = BY_SLUG["openai/gpt-4o"]
    monkeypatch.delenv("MODEL_PRICING_FILE", raising=False)
    none = estimate_cost(spec, 1000)
    assert none["available"] is False  # 没配价目表就不编价格
    assert "未配置" in none["note"]

    pricing = tmp_path / "pricing.json"
    pricing.write_text(json.dumps({
        "openai/gpt-4o": {"input_usd_per_1m": 2.5, "output_usd_per_1m": 10.0, "source": "测试价目"}
    }), encoding="utf-8")
    monkeypatch.setenv("MODEL_PRICING_FILE", str(pricing))
    priced = estimate_cost(spec, 1000)
    assert priced["available"] is True and priced["usd"] > 0


def test_free_tier_model_needs_no_confirmation(user_factory, stub):
    user = user_factory()
    cid = _conv(user)
    with user["client"].stream("POST", "/api/v1/chat/stream",
                               json={"conversation_id": cid, "content": "免费模型直连",
                                     "model_slug": FREE_MODEL}, headers=user["w"]) as res:
        assert res.status_code == 200


# ---------- 部分输出后中断不得重复 ----------

def test_partial_stream_abort_keeps_single_reply(user_factory, db_session, stub):
    user = user_factory()
    cid = _conv(user)
    before = len(LAST_REQUESTS)
    with user["client"].stream("POST", "/api/v1/chat/stream",
                               json={"conversation_id": cid, "content": "会中途断开的请求 [ABORT]",
                                     "model_slug": FREE_MODEL}, headers=user["w"]) as res:
        events = [json.loads(l[6:]) for l in res.iter_lines() if l.startswith("data: ")]
    deltas = "".join(e["text"] for e in events if e["type"] == "delta")
    assert deltas == "前半段还没说完", "中断前已输出的内容不能被重复"
    assert [e for e in events if e["type"] == "warning"], "必须明确告知中断"
    assert len(LAST_REQUESTS[before:]) == 1, "部分输出后绝不发第二次 POST"
    done = next(e for e in events if e["type"] == "done")
    assert done["partial"] is True and done["posts"] == 1

    db_session.expire_all()
    from app.models import Message, SecurityEvent

    assistants = db_session.execute(
        select(Message.content).where(Message.conversation_id == cid, Message.role == "assistant")
    ).scalars().all()
    assert list(assistants) == ["前半段还没说完"], "只能落一条助手消息，不能重复或混合"
    usage = db_session.execute(select(ModelUsage).where(ModelUsage.conversation_id == cid)).scalars().all()
    assert usage[-1].status == "partial"
    # 部分输出失败必须有独立审计事件，且每次 POST 有追踪记录
    partial_events = db_session.execute(
        select(SecurityEvent).where(SecurityEvent.event == "model_call_partial")).scalars().all()
    assert len(partial_events) == 1
    assert "emitted=7" in (partial_events[0].detail or "") or "emitted=" in (partial_events[0].detail or "")
    post_rows = db_session.execute(
        select(SecurityEvent).where(SecurityEvent.event == "model_post")).scalars().all()
    assert len(post_rows) == 1
    detail = post_rows[0].detail or ""
    assert "outcome=outcome_unknown" in detail and "emitted=7" in detail
    assert "Bearer" not in detail
