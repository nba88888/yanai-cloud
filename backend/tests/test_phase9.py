"""第九阶段：真实免费模型接入（免费优先、绝不自动降级到付费）。

这些测试只验证"路由与错误处理"这类可以离线断言的行为；
真实厂商的真实调用证据在 tools/free-model-acceptance.py 里跑（见运行报告）。

注意：本模块**不在 import 时改环境变量**，避免污染其它阶段测试的 Key 配置。
"""

import asyncio
import json

import pytest

from app.llm import registry, service
from app.llm.client import ModelNotConfigured, UpstreamError, provider_ready, stream_chat
from app.llm.registry import BY_SLUG, FREE_ROUTE_PRIORITY, MODELS
from tests.stub_provider import start

KEY_VARS = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY",
            "MOONSHOT_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY")


@pytest.fixture(scope="module", autouse=True)
def stub_server():
    server = start(8899)
    yield
    server.shutdown()


@pytest.fixture()
def no_keys(monkeypatch):
    for var in KEY_VARS:
        monkeypatch.delenv(var, raising=False)
    return monkeypatch


def _new_conv(user):
    return user["client"].post("/api/v1/conversations", json={"title": "免费模型"}, headers=user["w"]).json()["id"]


def _stream(client, headers, payload) -> list[dict]:
    with client.stream("POST", "/api/v1/chat/stream", json=payload, headers=headers) as res:
        assert res.status_code == 200, res.read()
        return [json.loads(l[6:]) for l in res.iter_lines() if l.startswith("data: ")]


# ---------- 一、注册表与官方额度 ----------

def test_free_catalog_entries_match_official_ids():
    assert BY_SLUG["openrouter/free"].upstream_model == "openrouter/free"
    assert BY_SLUG["openrouter/glm-5.3-free"].upstream_model == "z-ai/glm-5.3:free"
    assert BY_SLUG["openrouter/nemotron-lightning-free"].upstream_model == "nvidia/nemotron-3.5-lightning:free"
    assert BY_SLUG["openrouter/gemma-4-31b-free"].upstream_model == "google/gemma-4-31b-it:free"
    assert BY_SLUG["groq/gpt-oss-120b"].upstream_model == "openai/gpt-oss-120b"
    assert BY_SLUG["pollinations/openai-fast"].upstream_model == "openai-fast"
    for slug in FREE_ROUTE_PRIORITY:
        spec = BY_SLUG[slug]
        assert spec.free_tier is True, f"{slug} 出现在免费优先队列里，必须 free_tier=True"
        assert spec.note, f"{slug} 必须写明官方额度依据"


def test_risky_models_are_not_marked_free():
    """可能落到付费/已被厂商移出免费计划的两条历史条目必须按付费处理。"""
    assert BY_SLUG["openrouter/auto"].free_tier is False
    assert BY_SLUG["groq/llama-3-3-70b"].free_tier is False
    assert "openrouter/auto" not in FREE_ROUTE_PRIORITY
    assert "groq/llama-3-3-70b" not in FREE_ROUTE_PRIORITY


def test_pollinations_needs_no_key(no_keys):
    assert registry.requires_key("pollinations") is False
    assert provider_ready("pollinations") is True
    assert provider_ready("openrouter") is False


# ---------- 二、免费优先自动路由 ----------

def test_auto_route_prefers_openrouter_free(no_keys):
    no_keys.setenv("OPENROUTER_API_KEY", "k")
    route = service.pick_model(None)
    assert route.spec.slug == "openrouter/free"
    assert route.spec.free_tier is True


def test_auto_route_falls_back_to_keyless_channel(no_keys):
    route = service.pick_model("auto")
    assert route.spec.slug == "pollinations/openai-fast"
    assert route.spec.free_tier is True


def test_auto_route_never_returns_paid(no_keys):
    """只配了付费厂商 Key 时，自动路由要么走免费通道、要么明确拒绝，绝不落到付费模型。"""
    no_keys.setenv("OPENAI_API_KEY", "k")
    no_keys.setenv("ANTHROPIC_API_KEY", "k")
    route = service.pick_model(None)
    assert route.spec.free_tier is True
    assert route.spec.slug != "openai/gpt-4o-mini"


def test_auto_route_refuses_when_no_free_channel(no_keys, monkeypatch):
    """连免费通道都不可用时，必须明确报错而不是偷偷用付费模型。"""
    monkeypatch.setattr(service, "provider_ready", lambda provider: False)
    with pytest.raises(ModelNotConfigured):
        service.pick_model(None)


def test_backup_never_paid(no_keys):
    no_keys.setenv("OPENROUTER_API_KEY", "k")
    backup = service.backup_for(BY_SLUG["pollinations/openai-fast"])
    assert backup is not None and backup.free_tier is True
    # 只有付费 Key 时，不允许拿付费模型当备用
    no_keys.delenv("OPENROUTER_API_KEY", raising=False)
    no_keys.setenv("OPENAI_API_KEY", "k")
    assert service.backup_for(BY_SLUG["pollinations/openai-fast"]) is None


def test_paid_model_requires_confirmation_over_http(user_factory, no_keys):
    user = user_factory()
    cid = _new_conv(user)
    no_keys.setenv("OPENROUTER_API_KEY", "stub-key")
    res = user["client"].post(
        "/api/v1/chat/stream",
        json={"conversation_id": cid, "content": "付费巡检", "model_slug": "openrouter/auto"},
        headers=user["w"],
    )
    assert res.status_code == 402
    detail = res.json()["detail"]
    assert detail["type"] == "payment_required"
    assert detail["model"] == "openrouter/auto"


def test_free_model_streams_without_confirmation(user_factory, no_keys):
    user = user_factory()
    cid = _new_conv(user)
    no_keys.setenv("OPENROUTER_API_KEY", "stub-key")
    no_keys.setenv("OPENROUTER_BASE_URL", "http://127.0.0.1:8899/v1")
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "免费直连", "model_slug": "openrouter/free"})
    meta = [e for e in events if e["type"] == "meta"][0]
    assert meta["paid"] is False and meta["model"] == "openrouter/free"
    assert "".join(e["text"] for e in events if e["type"] == "delta")


# ---------- 三、额度耗尽/限流必须讲清楚 ----------

def _spec_with_upstream(upstream: str):
    from app.llm.registry import ModelSpec
    return ModelSpec("test/trigger", "触发用", "openrouter", "OpenRouter", upstream, "openai_compat", True)


def _collect(spec, env_setter):
    async def run():
        async for _ in stream_chat(spec, [{"role": "user", "content": "hi"}]):
            pass

    return asyncio.run(run())


def test_upstream_402_says_free_quota_and_no_charge(no_keys):
    no_keys.setenv("OPENROUTER_API_KEY", "stub-key")
    no_keys.setenv("OPENROUTER_BASE_URL", "http://127.0.0.1:8899/v1")
    with pytest.raises(UpstreamError) as ei:
        _collect(_spec_with_upstream("trigger-402"), no_keys)
    err = ei.value
    assert err.status == 402
    text = err.friendly()
    assert "免费额度" in text and "未产生任何付费调用" in text
    assert "45" in text  # Retry-After 必须透出


def test_upstream_429_says_rate_limited(no_keys):
    no_keys.setenv("OPENROUTER_API_KEY", "stub-key")
    no_keys.setenv("OPENROUTER_BASE_URL", "http://127.0.0.1:8899/v1")
    with pytest.raises(UpstreamError) as ei:
        _collect(_spec_with_upstream("trigger-429"), no_keys)
    err = ei.value
    assert err.status == 429
    text = err.friendly()
    assert "限流" in text and "12" in text


def test_upstream_503_limit_is_treated_as_quota_and_not_retried(no_keys):
    no_keys.setenv("OPENROUTER_API_KEY", "stub-key")
    no_keys.setenv("OPENROUTER_BASE_URL", "http://127.0.0.1:8899/v1")
    with pytest.raises(UpstreamError) as ei:
        _collect(_spec_with_upstream("trigger-503-limit"), no_keys)
    err = ei.value
    assert err.is_quota is True and err.retryable is False
    text = err.friendly()
    assert "满载" in text and "未产生任何付费调用" in text and "10" in text


def test_keyless_provider_has_no_authorization_header():
    from app.llm.client import _headers
    headers = _headers(BY_SLUG["pollinations/openai-fast"], None)
    assert "Authorization" not in headers
    assert headers["Content-Type"] == "application/json"


# ---------- 四、清单如实反映状态 ----------

def test_model_catalog_marks_free_and_keyless(user_factory):
    user = user_factory()
    body = user["client"].get("/api/v1/models").json()
    by_slug = {m["slug"]: m for m in body["models"]}
    assert by_slug["pollinations/openai-fast"]["configured"] is True
    assert by_slug["pollinations/openai-fast"]["requires_key"] is False
    assert by_slug["pollinations/openai-fast"]["free_tier"] is True
    assert by_slug["openrouter/free"]["rate_limit_note"]
    assert by_slug["openrouter/auto"]["free_tier"] is False
    assert body["total_count"] == len(body["models"]) == len(MODELS)
