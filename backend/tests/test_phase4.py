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
    assert body["total_count"] == len(body["models"]) == 8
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
                     {"conversation_id": cid, "content": "介绍一下你自己", "model_slug": "groq/llama-3-3-70b"})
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
    assert stored[0].model_slug == "groq/llama-3-3-70b"

    rows = db_session.execute(select(ModelUsage).where(ModelUsage.conversation_id == cid)).scalars().all()
    assert len(rows) == 1
    assert rows[0].prompt_tokens == 37 and rows[0].completion_tokens == 12
    assert rows[0].status == "ok" and rows[0].latency_ms is not None


def test_upstream_failure_switches_to_backup_model(db_session, user_factory):
    user = user_factory()
    cid = _new_conv(user)
    # gpt-4o-mini 在 stub 里固定 500 → 重试后切到备用（groq 已配置）
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "备用模型测试", "model_slug": "openai/gpt-4o-mini"})
    meta_events = [e for e in events if e["type"] == "meta"]
    assert any(m.get("fallback_from") == "openai/gpt-4o-mini" for m in meta_events)
    assert "自动切换" in (meta_events[-1].get("notice") or "")
    text = "".join(e["text"] for e in events if e["type"] == "delta")
    assert text.startswith("你好")

    db_session.expire_all()
    rows = db_session.execute(
        select(ModelUsage).where(ModelUsage.conversation_id == cid).order_by(ModelUsage.id)
    ).scalars().all()
    # 失败的主模型与成功的备用模型都要留痕，不能只留成功那条
    assert len(rows) == 2
    primary, backup = rows
    assert primary.model_slug == "openai/gpt-4o-mini" and primary.status == "failed"
    assert backup.fallback_from == "openai/gpt-4o-mini"
    assert backup.model_slug != "openai/gpt-4o-mini"
    assert backup.status in ("ok", "partial")


def test_auto_route_picks_configured_model(user_factory):
    user = user_factory()
    cid = _new_conv(user)
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "自动选择模型", "model_slug": "auto", "task": "fast"})
    meta = [e for e in events if e["type"] == "meta"][0]
    assert meta["model"] in ("groq/llama-3-3-70b", "openai/gpt-4o-mini")


def test_usage_summary_is_per_account(db_session, user_factory):
    a = user_factory()
    b = user_factory()
    cid = _new_conv(a)
    _stream(a["client"], a["w"], {"conversation_id": cid, "content": "记账", "model_slug": "groq/llama-3-3-70b"})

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
                           json={"conversation_id": cid, "content": "越权", "model_slug": "groq/llama-3-3-70b"},
                           headers=b["w"])
    assert res.status_code == 404
