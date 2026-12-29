"""第八阶段（免费优先）：零价模型接入、免费优先路由、限流不切付费、用量如实记账。

真实 HTTP/SSE 打到本地 stub；这里验证的是"路由与安全边界"，真实厂商调用在
验收脚本 tools/free-model-live-check.py 里用真 Key 跑（不在 CI 里跑，避免消耗额度）。
"""

import json
import os

import pytest
from sqlalchemy import select

# 必须在 app 导入前设置：只配置 OpenRouter（免费变体）与 Groq（免费额度）两家
os.environ["OPENROUTER_API_KEY"] = "stub-key-openrouter"
os.environ["OPENROUTER_BASE_URL"] = "http://127.0.0.1:8899/v1"
os.environ["GROQ_API_KEY"] = "stub-key-groq"
os.environ["GROQ_BASE_URL"] = "http://127.0.0.1:8899/v1"
# 故意配一个付费厂商的 Key：用来证明"即使付费 Key 存在，自动路由也不会选它"
os.environ["OPENAI_API_KEY"] = "stub-key-openai"
os.environ["OPENAI_BASE_URL"] = "http://127.0.0.1:8899/v1"
for absent in ("DEEPSEEK_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "MOONSHOT_API_KEY"):
    os.environ.pop(absent, None)

from app.llm.registry import BY_SLUG, FREE_FIRST, MODELS, is_free_class, is_free_only  # noqa: E402
from app.llm.service import pick_model  # noqa: E402
from app.models import ModelUsage, SecurityEvent  # noqa: E402
from tests.stub_provider import LAST_REQUESTS, start  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def stub_server():
    server = start(8899)
    yield
    server.shutdown()


def _stream(client, headers, payload) -> list[dict]:
    events: list[dict] = []
    with client.stream("POST", "/api/v1/chat/stream", json=payload, headers=headers) as res:
        assert res.status_code == 200, res.read()
        for line in res.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    return events


def _conv(user, title="免费模型"):
    return user["client"].post("/api/v1/conversations", json={"title": title}, headers=user["w"]).json()["id"]


def test_free_models_are_marked_with_real_limits(user_factory):
    user = user_factory()
    body = user["client"].get("/api/v1/models").json()
    by_slug = {m["slug"]: m for m in body["models"]}
    # 白名单内的零价 :free 变体必须存在、被标记零价，并带官方限流说明
    for slug in ("openrouter/glm-5.3-free", "openrouter/nemotron-3.5-lightning-free",
                 "openrouter/gemma-4-31b-free"):
        assert by_slug[slug]["zero_cost"] is True
        assert by_slug[slug]["free_tier"] is True
        assert "20 次/分钟" in by_slug[slug]["free_limits"]
    # 厂商免费路由（上游 ID 不是 :free 变体）：清单里仍如实展示，但本阶段禁止调用
    assert by_slug["openrouter/free"]["zero_cost"] is True
    assert "本阶段禁用" in by_slug["openrouter/free"]["label"]
    # Groq 免费额度模型：不是零价，但有官方免费额度，限流说明照抄官方
    assert by_slug["groq/gpt-oss-120b"]["free_tier"] is True
    assert "100 次/天" in by_slug["groq/gpt-oss-120b"]["free_limits"]
    # 可能计费的自动路由不能标成免费
    assert by_slug["openrouter/auto"]["zero_cost"] is False
    assert by_slug["openrouter/auto"]["free_tier"] is False
    # 付费模型一个都不能标成免费
    for slug in ("openai/gpt-4o", "deepseek/deepseek-chat", "moonshot/moonshot-v1-8k"):
        assert by_slug[slug]["zero_cost"] is False
        assert by_slug[slug]["free_tier"] is False
    # 厂商级免费口径也如实下发
    providers = {p["id"]: p for p in body["providers"]}
    assert "50 次/天" in providers["openrouter"]["free_limits"]
    assert providers["openrouter"]["configured"] is True


def test_model_registry_invariants():
    # 自动路由清单只能是白名单内的 :free 变体，付费模型与非 :free 模型一律不得进入
    for slug in FREE_FIRST:
        spec = BY_SLUG[slug]
        assert is_free_class(spec), f"{slug} 不是免费类却进了 free-first 清单"
        assert is_free_only(spec), f"{slug} 不在本阶段 :free 白名单里却进了 free-first 清单"
    paid = [m.slug for m in MODELS if not is_free_class(m)]
    assert paid, "应至少保留若干付费模型用于显式选择"
    assert not (set(paid) & set(FREE_FIRST))
    # 非 :free 的免费额度模型也不得进入自动路由
    for slug in ("openrouter/free", "groq/gpt-oss-120b", "groq/gpt-oss-20b", "google/gemini-2.0-flash"):
        assert slug not in FREE_FIRST


def test_auto_route_prefers_free_even_when_paid_key_exists():
    route = pick_model("auto")
    assert route.spec.slug in FREE_FIRST
    assert is_free_class(route.spec)
    assert is_free_only(route.spec)


def test_no_legacy_fallback_helpers_remain():
    """受控策略：旧的重试+跨厂商备用入口已删除，替换为白名单内的 stream_model_controlled。"""
    from app.llm import service as svc

    assert not hasattr(svc, "backup_for")
    assert not hasattr(svc, "stream_with_fallback")
    assert hasattr(svc, "stream_model_controlled")
    assert (svc.MAX_POSTS_PER_MESSAGE, svc.MAX_ATTEMPTS_PER_MODEL) == (3, 2)


def test_free_chat_streams_and_saves_with_real_usage(user_factory):
    user = user_factory()
    cid = _conv(user)
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "说一句问候", "model_slug": "openrouter/glm-5.3-free"})
    kinds = [e["type"] for e in events]
    assert kinds[0] == "meta" and "done" in kinds
    meta = events[0]
    assert meta["zero_cost"] is True and meta["paid"] is False
    text = "".join(e.get("text", "") for e in events if e["type"] == "delta")
    assert text.strip(), "必须真的收到流式内容"
    usage = next(e for e in events if e["type"] == "usage")
    assert usage["source"] == "provider"
    assert usage["prompt_tokens"] == 37 and usage["completion_tokens"] == 12

    # 落库：用户消息 + 助手消息 + 用量行
    detail = user["client"].get(f"/api/v1/conversations/{cid}", headers=user["w"]).json()
    rows = detail["messages"]
    roles = [m["role"] for m in rows]
    assert roles.count("user") == 1 and roles.count("assistant") == 1
    assert rows[-1]["content"] == text


def test_multi_turn_real_stream_keeps_context(user_factory):
    user = user_factory()
    cid = _conv(user, "多轮")
    for i in range(3):
        events = _stream(user["client"], user["w"],
                         {"conversation_id": cid, "content": f"第{i + 1}轮",
                          "model_slug": "openrouter/nemotron-3.5-lightning-free"})
        assert any(e["type"] == "delta" for e in events)
    detail = user["client"].get(f"/api/v1/conversations/{cid}", headers=user["w"]).json()
    rows = detail["messages"]
    assert len(rows) == 6  # 3 轮 × (用户 + 助手)


def test_quota_exhausted_three_posts_then_stop_no_paid_fallback(user_factory, db_session):
    """D/E/F：全部 429 时每个白名单模型各一次 POST、总数到 3 立即停止，失败如实记账并留审计。"""
    user = user_factory()
    cid = _conv(user)
    before = len(LAST_REQUESTS)
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "[QUOTA] 触发限流", "model_slug": "openrouter/glm-5.3-free"})
    sent = LAST_REQUESTS[before:]
    assert len(sent) == 3, f"总 POST 必须被限制在 3 次，实际发了 {len(sent)} 次"
    # 429 不重试原模型：三个上游各出现一次，顺序即白名单顺序
    assert [r["model"] for r in sent] == [
        "z-ai/glm-5.3:free", "nvidia/nemotron-3.5-lightning:free", "google/gemma-4-31b-it:free",
    ]
    # 没有内容产出，因此不应出现 fallback 元事件（切换只发生在产出之前）
    assert not [e for e in events if e["type"] == "meta" and e.get("fallback_from")]
    errors = [e for e in events if e["type"] == "error"]
    assert errors, events
    msg = errors[0]["message"]
    assert "免费额度" in msg and "不会自动切换到任何收费模型" in msg
    done = [e for e in events if e["type"] == "done"]
    assert done and done[0]["posts"] == 3

    db_session.expire_all()
    rows = db_session.execute(select(ModelUsage).where(ModelUsage.conversation_id == cid)).scalars().all()
    assert len(rows) == 1 and rows[0].status == "failed"
    assert rows[0].model_slug == "openrouter/gemma-4-31b-free"   # 记录最后一次尝试的真实模型
    assert rows[0].fallback_from == "openrouter/glm-5.3-free"
    assert rows[0].prompt_tokens is None and rows[0].completion_tokens is None
    assert rows[0].usage_source == "missing" and rows[0].error
    detail = db_session.execute(
        select(SecurityEvent).where(SecurityEvent.event == "model_call_retry")
    ).scalars().all()
    assert len(detail) == 1, "发生重试/切换必须留审计"
    assert "rate_limited:429" in (detail[0].detail or "") and "posts=3" in (detail[0].detail or "")
    assert "Bearer" not in (detail[0].detail or "")
    failed = db_session.execute(
        select(SecurityEvent).where(SecurityEvent.event == "model_call_failed")
    ).scalars().all()
    assert len(failed) == 1 and "openrouter/gemma-4-31b-free" in (failed[0].detail or "")
    # 审计日志里绝不能出现 Key 或请求头
    assert "Bearer" not in (failed[0].detail or "")

    # 每次真实上游 POST 都有一条独立追踪记录（seq/model/status/outcome/switched/usage/emitted）
    posts = db_session.execute(
        select(SecurityEvent).where(SecurityEvent.event == "model_post")
        .order_by(SecurityEvent.id)).scalars().all()
    assert len(posts) == 3, f"3 次 POST 必须有 3 条追踪记录，实际 {len(posts)}"
    for i, (row, upstream_slug) in enumerate(zip(posts, [
        "openrouter/glm-5.3-free", "openrouter/nemotron-3.5-lightning-free",
        "openrouter/gemma-4-31b-free",
    ]), start=1):
        detail = row.detail or ""
        assert f"seq={i}/3" in detail and f"model={upstream_slug}" in detail
        assert "status=429" in detail and "outcome=failed" in detail
        assert "emitted=0" in detail and "usage=-/missing" in detail
        assert "Bearer" not in detail and "sk-" not in detail
    assert "switched=yes" in (posts[0].detail or "")
    assert "switched=yes" in (posts[1].detail or "")
    assert "switched=no" in (posts[2].detail or "")


def test_single_post_per_message(user_factory):
    """C：成功路径只发一次上游 POST（上限仍是 3 次，失败重试/切换见其它用例）。"""
    user = user_factory()
    cid = _conv(user)
    before = len(LAST_REQUESTS)
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "只发一次", "model_slug": "openrouter/nemotron-3.5-lightning-free"})
    sent = LAST_REQUESTS[before:]
    assert len(sent) == 1, f"成功路径只能一次 POST，实际 {len(sent)} 次"
    # E：这次唯一请求必须是白名单内的真实上游 ID，不能出现任何付费模型
    assert sent[0]["model"] == "nvidia/nemotron-3.5-lightning:free"
    assert any(e["type"] == "delta" for e in events)


def test_missing_usage_is_marked_not_faked(user_factory):
    user = user_factory()
    cid = _conv(user)
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "[NOUSAGE] 无用量字段",
                      "model_slug": "openrouter/nemotron-3.5-lightning-free"})
    usage = next(e for e in events if e["type"] == "usage")
    assert usage["source"] == "missing"
    assert usage["prompt_tokens"] is None and usage["completion_tokens"] is None


def test_paid_models_are_blocked_even_with_confirmation(user_factory):
    """本阶段：付费模型在协议层就拒绝，confirm_paid=true 也不能绕过。"""
    user = user_factory()
    cid = _conv(user)
    res = user["client"].post("/api/v1/chat/stream",
                              json={"conversation_id": cid, "content": "你好",
                                    "model_slug": "openai/gpt-4o-mini", "confirm_paid": True},
                              headers=user["w"])
    assert res.status_code == 403
    assert res.json()["detail"]["type"] == "free_only_violation"


# ---------- 状态码分级（HTTP 层，本地 stub 真实返回状态码） ----------

def test_429_switches_to_next_free_model_then_succeeds(user_factory, db_session):
    """429 不重试原模型：切到下一条免费白名单模型后成功，字段与用量语义一致。"""
    user = user_factory()
    cid = _conv(user)
    before = len(LAST_REQUESTS)
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "[QUOTA_ONE:z-ai/glm-5.3:free] 切一次",
                      "model_slug": "openrouter/glm-5.3-free"})
    sent = LAST_REQUESTS[before:]
    assert [r["model"] for r in sent] == [
        "z-ai/glm-5.3:free", "nvidia/nemotron-3.5-lightning:free"], "429 后不得重试原模型"
    metas = [e for e in events if e["type"] == "meta" and e.get("fallback_from")]
    assert metas and metas[0]["fallback_from"] == "openrouter/glm-5.3-free"
    assert metas[0]["posts"] == 2 and metas[0]["switched"] is True
    text = "".join(e.get("text", "") for e in events if e["type"] == "delta")
    assert text.strip()
    done = next(e for e in events if e["type"] == "done")
    assert done["posts"] == 2 and done["switched"] is True and done["partial"] is False

    db_session.expire_all()
    rows = db_session.execute(select(ModelUsage).where(ModelUsage.conversation_id == cid)).scalars().all()
    assert len(rows) == 1
    assert rows[0].status == "ok"
    assert rows[0].model_slug == "openrouter/nemotron-3.5-lightning-free"
    assert rows[0].fallback_from == "openrouter/glm-5.3-free"
    retry = db_session.execute(select(SecurityEvent).where(SecurityEvent.event == "model_call_retry")).scalars().all()
    assert len(retry) == 1 and "rate_limited:429" in (retry[0].detail or "")
    assert "Bearer" not in (retry[0].detail or "")


def test_402_fail_fast_single_post_no_switch(user_factory, db_session):
    """402 与 429 完全分开：账户级问题 fail-fast，只 1 次 POST、不切换，并留专门审计事件。"""
    user = user_factory()
    cid = _conv(user)
    before = len(LAST_REQUESTS)
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "[HTTP:402] 余额不足",
                      "model_slug": "openrouter/glm-5.3-free"})
    sent = LAST_REQUESTS[before:]
    assert len(sent) == 1, f"402 只能发 1 次 POST，实际 {len(sent)} 次"
    assert not [e for e in events if e["type"] == "meta" and e.get("fallback_from")]
    errors = [e for e in events if e["type"] == "error"]
    assert errors and errors[0]["error_type"] == "payment_required" and errors[0]["status"] == 402
    assert "402" in errors[0]["message"]

    db_session.expire_all()
    rows = db_session.execute(select(ModelUsage).where(ModelUsage.conversation_id == cid)).scalars().all()
    assert len(rows) == 1 and rows[0].status == "failed" and rows[0].fallback_from is None
    paid_events = db_session.execute(
        select(SecurityEvent).where(SecurityEvent.event == "model_payment_required")).scalars().all()
    assert len(paid_events) == 1
    assert "Bearer" not in (paid_events[0].detail or "")


@pytest.mark.parametrize(("code", "kind"), [
    ("401", "upstream_auth"), ("403", "upstream_auth"), ("400", "upstream_request"),
])
def test_401_403_400_fail_fast_single_post(user_factory, db_session, code, kind):
    """401/403/400：不重试、不切换，把准确错误类型与状态码回给上层。"""
    user = user_factory()
    cid = _conv(user)
    before = len(LAST_REQUESTS)
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": f"[HTTP:{code}] 触发 {code}",
                      "model_slug": "openrouter/glm-5.3-free"})
    sent = LAST_REQUESTS[before:]
    assert len(sent) == 1, f"{code} 不得重试或切换，实际 {len(sent)} 次 POST"
    errors = [e for e in events if e["type"] == "error"]
    assert errors and errors[0]["error_type"] == kind and errors[0]["status"] == int(code)
    assert not [e for e in events if e["type"] == "meta" and e.get("fallback_from")]


def test_5xx_retries_same_model_once_then_switches(user_factory, db_session):
    """5xx：同模型有限重试一次，仍失败可切下一条免费模型，总数仍 ≤3，并保留原始状态码。"""
    user = user_factory()
    cid = _conv(user)
    before = len(LAST_REQUESTS)
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "[HTTP:500] 服务端错误",
                      "model_slug": "openrouter/glm-5.3-free"})
    sent = LAST_REQUESTS[before:]
    assert [r["model"] for r in sent] == [
        "z-ai/glm-5.3:free", "z-ai/glm-5.3:free", "nvidia/nemotron-3.5-lightning:free"]
    errors = [e for e in events if e["type"] == "error"]
    assert errors and errors[0]["error_type"] == "upstream_5xx" and errors[0]["status"] == 500
    done = next(e for e in events if e["type"] == "done")
    assert done["posts"] == 3


def test_empty_response_is_not_success_and_not_retried(user_factory, db_session):
    """空回答：不得记成功、不得保存空助手消息、不得重试。"""
    user = user_factory()
    cid = _conv(user)
    before = len(LAST_REQUESTS)
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "[EMPTY] 空回答",
                      "model_slug": "openrouter/glm-5.3-free"})
    sent = LAST_REQUESTS[before:]
    assert len(sent) == 1, "空回答不得触发重试"
    assert not [e for e in events if e["type"] == "delta" and e.get("text")]
    errors = [e for e in events if e["type"] == "error"]
    assert errors and errors[0]["error_type"] == "empty_response"

    db_session.expire_all()
    rows = db_session.execute(select(ModelUsage).where(ModelUsage.conversation_id == cid)).scalars().all()
    assert len(rows) == 1 and rows[0].status == "empty_response", "空回答不能记 ok"
    from app.models import Message
    assistants = db_session.execute(
        select(Message).where(Message.conversation_id == cid, Message.role == "assistant")).scalars().all()
    assert assistants == [], "空回答不得保存空助手消息"
    empty_events = db_session.execute(
        select(SecurityEvent).where(SecurityEvent.event == "model_call_empty")).scalars().all()
    assert len(empty_events) == 1
