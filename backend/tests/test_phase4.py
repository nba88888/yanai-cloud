"""第四阶段：模型适配层（真实 HTTP/SSE 到本地 stub，不伪造厂商回复）。"""

import json
import os

import pytest
from sqlalchemy import select

# 必须在 app 调用前设置：把 base_url 指向本地 stub，只配置两个厂商
os.environ["OPENAI_API_KEY"] = "stub-key-openai"
os.environ["OPENAI_BASE_URL"] = "http://127.0.0.1:8899/v1"
os.environ["GROQ_API_KEY"] = "stub-key-groq"
os.environ["GROQ_BASE_URL"] = "http://127.0.0.1:8899/v1"
for absent in ("DEEPSEEK_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY",
               "MOONSHOT_API_KEY", "OPENROUTER_API_KEY"):
    os.environ.pop(absent, None)

from app.models import Message, ModelUsage  # noqa: E402
from tests.stub_provider import start  # noqa: E402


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


def _new_conv(user, title="模型测试"):
    return user["client"].post("/api/v1/conversations", json={"title": title}, headers=user["w"]).json()["id"]


def test_model_catalog_reports_connection_honestly(user_factory):
    user = user_factory()
    body = user["client"].get("/api/v1/models").json()
    assert body["total_count"] == len(body["models"])
    assert body["total_count"] >= 12
    by_slug = {m["slug"]: m for m in body["models"]}
    assert by_slug["openai/gpt-4o-mini"]["configured"] is True
    assert by_slug["deepseek/deepseek-chat"]["configured"] is False
    assert body["configured_count"] == sum(1 for m in body["models"] if m["configured"])
    # 未配置的厂商必须带出需要的环境变量名，方便用户知道要配什么
    assert by_slug["deepseek/deepseek-chat"]["key_env"] == "DEEPSEEK_API_KEY"
    assert "未连接" in body["note"]


def test_unconfigured_model_refuses_without_request(user_factory):
    user = user_factory()
    cid = _new_conv(user)
    res = user["client"].post("/api/v1/chat/stream",
                              json={"conversation_id": cid, "content": "你好", "model_slug": "deepseek/deepseek-chat"},
                              headers=user["w"])
    assert res.status_code == 409
    assert "未配置 API Key" in res.json()["detail"]


def test_unknown_model_rejected(user_factory):
    user = user_factory()
    cid = _new_conv(user)
    res = user["client"].post("/api/v1/chat/stream",
                              json={"conversation_id": cid, "content": "hi", "model_slug": "openai/not-exist"},
                              headers=user["w"])
    assert res.status_code == 400


def test_streaming_happy_path_persists_message_and_usage(db_session, user_factory):
    user = user_factory()
    cid = _new_conv(user)
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "介绍一下你自己", "model_slug": "groq/gpt-oss-120b"})
    kinds = [e["type"] for e in events]
    assert kinds[0] == "meta" and kinds[-1] == "done"
    text = "".join(e["text"] for e in events if e["type"] == "delta")
    assert text == "你好，我是stub 模型（真实 SSE 流）"

    usage_evt = [e for e in events if e["type"] == "usage"][0]
    assert usage_evt["prompt_tokens"] == 37 and usage_evt["completion_tokens"] == 12
    assert usage_evt["source"] == "provider"

    db_session.expire_all()
    stored = db_session.execute(
        select(Message).where(Message.conversation_id == cid, Message.role == "assistant")
    ).scalars().all()
    assert len(stored) == 1 and stored[0].content == text
    assert stored[0].model_slug == "groq/gpt-oss-120b"

    rows = db_session.execute(select(ModelUsage).where(ModelUsage.conversation_id == cid)).scalars().all()
    assert len(rows) == 1
    assert rows[0].prompt_tokens == 37 and rows[0].completion_tokens == 12
    assert rows[0].status == "ok" and rows[0].latency_ms is not None


def test_paid_model_failure_does_not_auto_switch(db_session, user_factory):
    """v0.8.0 起：付费模型失败不再自动切到别的厂商，避免产生未确认的费用。"""
    user = user_factory()
    cid = _new_conv(user)
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "备用模型测试", "model_slug": "openai/gpt-4o-mini",
                      "confirm_paid": True})
    meta_events = [e for e in events if e["type"] == "meta"]
    assert not any(m.get("fallback_from") for m in meta_events), "付费模型不应自动切换"
    errors = [e for e in events if e["type"] == "error"]
    assert errors and "失败" in errors[0]["message"]

    db_session.expire_all()
    row = db_session.execute(select(ModelUsage).where(ModelUsage.conversation_id == cid)).scalars().one()
    assert row.model_slug == "openai/gpt-4o-mini"
    assert row.fallback_from is None
    assert row.status == "failed"


def test_auto_route_picks_configured_model(user_factory):
    user = user_factory()
    cid = _new_conv(user)
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "自动选择模型", "model_slug": "auto", "task": "fast"})
    meta = [e for e in events if e["type"] == "meta"][0]
    from app.llm.registry import BY_SLUG, FREE_FIRST
    assert meta["model"] in FREE_FIRST, meta["model"]
    assert BY_SLUG[meta["model"]].zero_cost or BY_SLUG[meta["model"]].free_limits


def test_usage_summary_is_per_account(db_session, user_factory):
    a = user_factory()
    b = user_factory()
    cid = _new_conv(a)
    _stream(a["client"], a["w"], {"conversation_id": cid, "content": "记账", "model_slug": "groq/gpt-oss-120b"})

    mine = a["client"].get("/api/v1/usage/summary").json()
    assert mine["by_model"][0]["calls"] == 1
    assert mine["by_model"][0]["prompt_tokens"] == 37
    assert "不内置价格表" in mine["cost_note"]

    others = b["client"].get("/api/v1/usage/summary").json()
    assert others["by_model"] == [] and others["recent"] == []


def test_cannot_stream_into_others_conversation(user_factory):
    a = user_factory()
    b = user_factory()
    cid = _new_conv(a)
    res = b["client"].post("/api/v1/chat/stream",
                           json={"conversation_id": cid, "content": "越权", "model_slug": "groq/gpt-oss-120b"},
                           headers=b["w"])
    assert res.status_code == 404
