"""第四阶段模型适配层测试：协议适配、SSE 解析、超时、重试、断流、备用与用量记账。

所有上游请求都打到本地 stub（tests/stub_llm.py），真实走 HTTP/SSE：
不调用任何厂商付费接口，也不伪造“模型回复”之外的用途。
"""

import json

import httpx
import pytest
from sqlalchemy import select

from app.llm import client as llm_client
from app.llm.client import ModelNotConfigured, StreamChunk, UpstreamError, _headers, _payload, api_key_for, stream_chat
from app.llm.registry import BY_SLUG, MODELS, PROVIDERS
from app.llm.service import (
    StreamInterrupted,
    backup_for,
    is_retryable,
    model_catalog,
    pick_model,
    provider_catalog,
    stream_with_fallback,
)
from app.models import Message, ModelUsage
from tests.stub_llm import StubLLM

PROVIDER_ENVS = {p: cfg["key_env"] for p, cfg in PROVIDERS.items()}


@pytest.fixture(scope="module")
def stub():
    server = StubLLM().start()
    yield server
    server.stop()


@pytest.fixture()
def only(stub, monkeypatch):
    """只把指定厂商配成“已连接”，其余全部清空，保证每次测试的 Key 环境是确定的。"""

    def apply(*providers: str) -> StubLLM:
        for provider, env in PROVIDER_ENVS.items():
            monkeypatch.delenv(env, raising=False)
            monkeypatch.delenv(f"{provider.upper()}_BASE_URL", raising=False)
        for provider in providers:
            monkeypatch.setenv(PROVIDER_ENVS[provider], f"stub-key-{provider}")
            monkeypatch.setenv(f"{provider.upper()}_BASE_URL", stub.base_url + ("/v1" if provider != "anthropic" else ""))
        stub.reset()
        return stub

    return apply


def _collect(gen):
    """把 stream_with_fallback 的异步生成器跑成列表（测试内同步调用）。"""

    async def run():
        out = []
        async for item in gen:
            out.append(item)
        return out

    import asyncio

    return asyncio.run(run())


def _stream(client, headers, payload) -> list[dict]:
    events = []
    with client.stream("POST", "/api/v1/chat/stream", json=payload, headers=headers) as res:
        assert res.status_code == 200, res.read()
        for line in res.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    return events


def _conv(user, title="模型测试"):
    res = user["client"].post("/api/v1/conversations", json={"title": title}, headers=user["w"])
    assert res.status_code in (200, 201), res.text
    return res.json()["id"]


# ---------------- 注册表：7 厂商 / 8 模型 ----------------


def test_registry_has_seven_providers_and_eight_distinct_models():
    assert len(PROVIDERS) == 7
    assert len(MODELS) == 8
    assert len({m.slug for m in MODELS}) == 8
    assert {m.provider for m in MODELS} <= set(PROVIDERS)
    # 每个厂商都有自己的 base_url / key_env / 适配器，且没有重复的模型字符串
    for pid, cfg in PROVIDERS.items():
        assert cfg["base_url"].startswith("https://")
        assert cfg["key_env"].endswith("_API_KEY")
        assert cfg["adapter"] in ("openai_compat", "anthropic")
    pairs = [(m.provider, m.upstream_model) for m in MODELS]
    assert len(pairs) == len(set(pairs))
    # 两家厂商用 anthropic / openai_compat 各自真实协议
    assert BY_SLUG["anthropic/claude-3-5-haiku"].adapter == "anthropic"
    assert all(BY_SLUG[s].adapter == "openai_compat" for s in BY_SLUG if s != "anthropic/claude-3-5-haiku")


def test_free_tier_flags_are_declared_not_guessed():
    assert BY_SLUG["google/gemini-2.0-flash"].free_tier is True
    assert BY_SLUG["groq/llama-3-3-70b"].free_tier is True
    assert BY_SLUG["openai/gpt-4o"].free_tier is False
    for slug in ("google/gemini-2.0-flash", "groq/llama-3-3-70b", "openrouter/auto"):
        assert BY_SLUG[slug].note, "声称有免费额度就必须写明限制，不能只给一个布尔值"


# ---------------- 协议适配：请求体与请求头 ----------------


def test_openai_compat_payload_passes_messages_and_stream_flag():
    spec = BY_SLUG["deepseek/deepseek-chat"]
    body = _payload(spec, [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}], True)
    assert body["model"] == "deepseek-chat"
    assert body["stream"] is True
    assert body["messages"] == [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}]
    headers = _headers(spec, "k-123")
    assert headers["Authorization"] == "Bearer k-123"


def test_anthropic_payload_lifts_system_and_uses_x_api_key():
    spec = BY_SLUG["anthropic/claude-3-5-haiku"]
    body = _payload(spec, [{"role": "system", "content": "你是盐AI"}, {"role": "user", "content": "U"}], True)
    assert body["system"] == "你是盐AI"
    assert body["messages"] == [{"role": "user", "content": "U"}]
    assert body["max_tokens"] == 2048
    headers = _headers(spec, "sk-ant-test")
    assert headers["x-api-key"] == "sk-ant-test"
    assert headers["anthropic-version"] == "2023-06-01"
    assert "Authorization" not in headers


def test_base_url_override_and_missing_key(only):
    stub = only("groq")
    assert llm_client.base_url_for("groq") == stub.base_url + "/v1"
    assert api_key_for("groq") == "stub-key-groq"
    assert api_key_for("moonshot") is None


# ---------------- SSE 解析 ----------------


def test_openai_stream_yields_text_and_provider_usage(only):
    stub = only("groq")
    stub.expect("llama-3.3-70b-versatile", "ok")

    async def run():
        chunks = [c async for c in stream_chat(BY_SLUG["groq/llama-3-3-70b"], [{"role": "user", "content": "hi"}])]
        return chunks

    import asyncio

    chunks = asyncio.run(run())
    assert "".join(c.delta for c in chunks) == "你好，我是stub"
    final = chunks[-1]
    assert final.done is True
    assert final.usage.prompt_tokens == 37
    assert final.usage.completion_tokens == 12
    assert final.usage.source == "provider"
    assert final.raw_model == "llama-3.3-70b-versatile"
    assert stub.hit_count() == 1


def test_anthropic_stream_parses_block_delta_and_usage(only):
    stub = only("anthropic")

    async def run():
        return [c async for c in stream_chat(BY_SLUG["anthropic/claude-3-5-haiku"], [{"role": "user", "content": "hi"}])]

    import asyncio

    chunks = asyncio.run(run())
    assert "".join(c.delta for c in chunks) == "你好（anthropic）"
    final = chunks[-1]
    assert final.usage.prompt_tokens == 11
    assert final.usage.completion_tokens == 7
    assert final.usage.source == "provider"
    assert stub.headers_seen[0]["x-api-key"] == "stub-key-anthropic"
    assert stub.bodies_seen[0]["stream"] is True


def test_missing_usage_is_recorded_as_missing_not_faked(only):
    stub = only("groq")
    stub.expect("llama-3.3-70b-versatile", "ok_no_usage")

    async def run():
        return [c async for c in stream_chat(BY_SLUG["groq/llama-3-3-70b"], [{"role": "user", "content": "hi"}])]

    import asyncio

    final = asyncio.run(run())[-1]
    assert final.usage.prompt_tokens is None
    assert final.usage.completion_tokens is None
    assert final.usage.source == "missing"


def test_upstream_400_raises_upstream_error_with_status(only):
    stub = only("groq")
    stub.expect("llama-3.3-70b-versatile", "http_400")

    async def run():
        return [c async for c in stream_chat(BY_SLUG["groq/llama-3-3-70b"], [{"role": "user", "content": "hi"}])]

    import asyncio

    with pytest.raises(UpstreamError) as exc:
        asyncio.run(run())
    assert exc.value.status == 400


def test_read_timeout_is_enforced(only):
    stub = only("groq")
    stub.expect("llama-3.3-70b-versatile", "slow:1.2")

    async def run():
        return [c async for c in stream_chat(BY_SLUG["groq/llama-3-3-70b"], [{"role": "user", "content": "hi"}], timeout=0.3)]

    import asyncio

    with pytest.raises(httpx.TimeoutException):
        asyncio.run(run())


def test_no_request_is_sent_without_key(only):
    stub = only()  # 一个都没配
    with pytest.raises(ModelNotConfigured):
        _collect(stream_with_fallback(BY_SLUG["groq/llama-3-3-70b"], [{"role": "user", "content": "hi"}], retry_backoff=0))
    assert stub.hit_count() == 0


# ---------------- 重试与备用 ----------------


def test_retry_succeeds_after_transient_500(only):
    stub = only("groq")
    stub.expect("llama-3.3-70b-versatile", "http_500", "ok")
    items = _collect(stream_with_fallback(BY_SLUG["groq/llama-3-3-70b"], [{"role": "user", "content": "hi"}], retry_backoff=0))
    text = "".join(c.delta for c, _ in items)
    assert text == "你好，我是stub"          # 只出现一次，没有重复前缀
    assert stub.hit_count() == 2             # 恰好重试一次
    assert all(spec.slug == "groq/llama-3-3-70b" for _, spec in items)


def test_401_is_not_retried_and_not_fallen_back(only):
    stub = only("groq", "openai")
    stub.expect("llama-3.3-70b-versatile", "http_401")
    with pytest.raises(UpstreamError) as exc:
        _collect(stream_with_fallback(BY_SLUG["groq/llama-3-3-70b"], [{"role": "user", "content": "hi"}], retry_backoff=0))
    assert exc.value.status == 401
    assert stub.hit_count() == 1             # Key 错了不该再烧一次调用，也不该偷偷换厂商


def test_midstream_break_is_not_retried_to_avoid_duplicate_output(only):
    stub = only("groq")
    stub.expect("llama-3.3-70b-versatile", "midbreak")
    seen = []

    async def run():
        async for chunk, spec in stream_with_fallback(BY_SLUG["groq/llama-3-3-70b"], [{"role": "user", "content": "hi"}], retry_backoff=0):
            seen.append((chunk, spec))

    import asyncio

    with pytest.raises(StreamInterrupted):
        asyncio.run(run())
    text = "".join(c.delta for c, _ in seen)
    assert text == "你好"                    # 只保留已经收到的部分，不再重来
    assert stub.hit_count() == 1             # 没有第二次付费调用


def test_retryable_failure_switches_to_backup_with_reason(only):
    stub = only("openai", "groq")
    stub.expect("gpt-4o-mini", "http_500")
    stub.expect("llama-3.3-70b-versatile", "ok")
    items = _collect(stream_with_fallback(BY_SLUG["openai/gpt-4o-mini"], [{"role": "user", "content": "hi"}], retry_backoff=0))
    first_chunk, first_spec = items[0]
    assert first_spec.slug != "openai/gpt-4o-mini"
    assert first_chunk.failure and "500" in first_chunk.failure
    assert "".join(c.delta for c, _ in items) == "你好，我是stub"


def test_no_backup_raises_original_error(only):
    stub = only("openai")
    stub.expect("gpt-4o-mini", "http_503")
    with pytest.raises(UpstreamError) as exc:
        _collect(stream_with_fallback(BY_SLUG["openai/gpt-4o-mini"], [{"role": "user", "content": "hi"}], retry_backoff=0))
    assert exc.value.status == 503
    assert stub.hit_count() == 2             # 仍是两次尝试，然后如实失败


@pytest.mark.parametrize(
    "exc,expected",
    [
        (UpstreamError(429, "rate"), True),
        (UpstreamError(500, "boom"), True),
        (UpstreamError(408, "timeout"), True),
        (UpstreamError(400, "bad"), False),
        (UpstreamError(401, "auth"), False),
        (UpstreamError(404, "missing"), False),
        (httpx.ReadTimeout("t"), True),
        (httpx.ConnectError("c"), True),
        (ValueError("other"), False),
    ],
)
def test_retryable_classification(exc, expected):
    assert is_retryable(exc) is expected


def test_backup_prefers_other_provider_with_key(only):
    only("openai", "moonshot")
    spec = BY_SLUG["openai/gpt-4o-mini"]
    backup = backup_for(spec)
    assert backup is not None and backup.provider != "openai"


def test_pick_model_auto_only_returns_configured(only):
    only("moonshot")
    route = pick_model("auto", "fast")
    assert route.spec.provider == "moonshot"
    with pytest.raises(KeyError):
        pick_model("nonexistent/model")


# ---------------- 接口层：SSE 与用量记账 ----------------


def test_catalog_never_exposes_key_material(only):
    only("groq")
    catalog = model_catalog()
    providers = provider_catalog()
    blob = json.dumps(catalog, ensure_ascii=False) + json.dumps(providers, ensure_ascii=False)
    assert "stub-key-groq" not in blob
    assert all("key_env" in row for row in catalog)
    assert {row["id"] for row in providers} == set(PROVIDERS)


def test_stream_partial_after_midstream_break_is_recorded_once(db_session, user_factory, only):
    stub = only("groq")
    stub.expect("llama-3.3-70b-versatile", "midbreak")
    user = user_factory()
    cid = _conv(user)
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "断流测试", "model_slug": "groq/llama-3-3-70b"})
    text = "".join(e["text"] for e in events if e["type"] == "delta")
    assert text == "你好"
    assert [e["type"] for e in events][-1] == "done"
    assert any(e["type"] == "warning" for e in events)
    assert stub.hit_count() == 1

    db_session.expire_all()
    stored = db_session.execute(
        select(Message).where(Message.conversation_id == cid, Message.role == "assistant")
    ).scalars().all()
    assert len(stored) == 1 and stored[0].content == "你好"
    rows = db_session.execute(select(ModelUsage).where(ModelUsage.conversation_id == cid)).scalars().all()
    assert len(rows) == 1 and rows[0].status == "partial"
    assert rows[0].usage_source == "missing"


def test_stream_fallback_records_failed_primary_and_successful_backup(db_session, user_factory, only):
    stub = only("openai", "groq")
    stub.expect("gpt-4o-mini", "http_500")
    stub.expect("llama-3.3-70b-versatile", "ok")
    user = user_factory()
    cid = _conv(user)
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "备用模型", "model_slug": "openai/gpt-4o-mini"})
    text = "".join(e["text"] for e in events if e["type"] == "delta")
    assert text == "你好，我是stub"          # 主模型没吐字，所以备用模型的输出不重复
    assert [e["type"] for e in events][-1] == "done"

    db_session.expire_all()
    rows = db_session.execute(
        select(ModelUsage).where(ModelUsage.conversation_id == cid).order_by(ModelUsage.id)
    ).scalars().all()
    assert len(rows) == 2, "失败的主模型和成功的备用模型都要各记一条"
    failed, ok = rows
    assert failed.model_slug == "openai/gpt-4o-mini" and failed.status == "failed"
    assert failed.prompt_tokens is None and failed.usage_source == "missing"
    assert ok.status == "ok" and ok.model_slug != "openai/gpt-4o-mini"
    assert ok.fallback_from == "openai/gpt-4o-mini"
    assert ok.prompt_tokens == 37


def test_stream_auth_error_surfaces_without_fallback(db_session, user_factory, only):
    stub = only("openai")
    stub.expect("gpt-4o-mini", "http_401")
    user = user_factory()
    cid = _conv(user)
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "鉴权错误", "model_slug": "openai/gpt-4o-mini"})
    assert any(e["type"] == "error" for e in events)
    assert stub.hit_count() == 1
    db_session.expire_all()
    rows = db_session.execute(select(ModelUsage).where(ModelUsage.conversation_id == cid)).scalars().all()
    assert len(rows) == 1 and rows[0].status == "failed"
    assert "401" in (rows[0].error or "")
