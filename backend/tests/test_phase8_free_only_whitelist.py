"""Phase 8 第一阶段：FREE_ONLY 白名单硬闸（只允许 OpenRouter :free 零价变体）。

覆盖点（对应验收要求）：
1. auto 首选必须是三个真实 :free 上游模型之一
2. 三个白名单模型都能正常通过路由检查
3. openrouter/free（上游 ID 非 :free）被拒绝
4. Groq / Gemini 等非 :free 模型被拒绝
5. 显式付费模型被拒绝
6. 客户端传 confirm_paid=true 仍然不能绕过
7. 受控免费调用：一条消息最多 3 次上游 POST、同一模型最多 2 次；429 不重试原模型但可受控切到下一条
   免费白名单模型；402/401/403/400 fail-fast（不重试、不切换）；5xx 与"连接未建立"有限重试；
   读/写超时与响应中断按结果未知处理（不重试、不切换）；已输出部分内容后立即停止；整链有总时间预算
8. 每次真实上游 POST 都有独立追踪记录（seq/model/status/outcome/switched/usage/emitted）
9. 判定基于最终解析出的 provider + upstream ID，而不是只看 slug
10. 最底层 client.stream_chat 在任何 HTTP 之前拒绝非白名单模型
11. 地址防护 fail-closed：生产/缺失/拼错/未知的 ENVIRONMENT 一律拒绝 BASE_URL 覆盖，开发/测试只允许回环
12. 一次性验收脚本（live-check）每模型最多一次 POST、失败即停，与生产策略相互独立

真实厂商调用不在这里跑；这里只验证路由与安全边界。
"""

import asyncio
import json
import os

import pytest

os.environ["OPENROUTER_API_KEY"] = "stub-key-openrouter"
os.environ["OPENROUTER_BASE_URL"] = "http://127.0.0.1:8899/v1"
# 故意同时配好 Groq / Gemini 的 Key：证明"即使有别的厂商 Key，也不会被自动或显式选中"
os.environ["GROQ_API_KEY"] = "stub-key-groq"
os.environ["GROQ_BASE_URL"] = "http://127.0.0.1:8899/v1"
os.environ["GEMINI_API_KEY"] = "stub-key-gemini"
os.environ["GEMINI_BASE_URL"] = "http://127.0.0.1:8899/v1"

from app.llm import service as svc  # noqa: E402
from app.llm.client import (  # noqa: E402
    PaymentRequiredError, RateLimitError, UpstreamAuthError, UpstreamConnectError,
    UpstreamOutcomeUnknown, UpstreamRequestError, UpstreamServerError,
)
from app.llm.registry import (  # noqa: E402
    BY_SLUG, FREE_FIRST, FREE_ONLY_SLUGS, FREE_ONLY_UPSTREAM, ModelSpec, is_free_only,
)
from app.llm.service import FreeOnlyViolation, pick_model  # noqa: E402
from tests.stub_provider import start  # noqa: E402

EXPECTED_UPSTREAM = {
    "openrouter/glm-5.3-free": "z-ai/glm-5.3:free",
    "openrouter/nemotron-3.5-lightning-free": "nvidia/nemotron-3.5-lightning:free",
    "openrouter/gemma-4-31b-free": "google/gemma-4-31b-it:free",
}

NOT_ALLOWED = [
    "openrouter/free",              # 厂商免费路由，上游 ID 非 :free
    "groq/gpt-oss-120b",            # Groq 免费额度，非 :free 变体
    "groq/gpt-oss-20b",
    "google/gemini-2.0-flash",      # Gemini 免费额度，非 :free 变体
    "openai/gpt-4o-mini",           # 显式付费
    "openai/gpt-4o",
    "anthropic/claude-3-5-haiku",
    "deepseek/deepseek-chat",
    "moonshot/moonshot-v1-8k",
    "openrouter/auto",              # 可能计费的自动路由
]


@pytest.fixture(scope="module", autouse=True)
def stub_server():
    try:
        server = start(8899)
    except OSError:
        yield
        return
    yield
    server.shutdown()


def _conv(user, title="白名单"):
    return user["client"].post("/api/v1/conversations", json={"title": title}, headers=user["w"]).json()["id"]


def test_whitelist_is_exactly_three_real_upstream_ids():
    assert FREE_ONLY_SLUGS == (
        "openrouter/glm-5.3-free",
        "openrouter/nemotron-3.5-lightning-free",
        "openrouter/gemma-4-31b-free",
    )
    assert FREE_ONLY_UPSTREAM == frozenset(EXPECTED_UPSTREAM.values())
    for slug, upstream in EXPECTED_UPSTREAM.items():
        spec = BY_SLUG[slug]
        assert spec.upstream_model == upstream, "上游 ID 必须是核实的真实 ID，不得拼接改写"
        assert upstream.endswith(":free")
        assert spec.provider == "openrouter"
        assert is_free_only(spec) is True


def test_auto_route_picks_one_of_whitelist_first():
    route = pick_model("auto")
    assert route.spec.slug in FREE_ONLY_SLUGS
    assert route.spec.slug == FREE_FIRST[0]
    assert route.spec.upstream_model in FREE_ONLY_UPSTREAM
    assert is_free_only(route.spec) is True


@pytest.mark.parametrize("slug", list(EXPECTED_UPSTREAM))
def test_whitelisted_models_pass_route_check(slug):
    route = pick_model(slug)
    assert route.spec.slug == slug
    assert is_free_only(route.spec) is True


@pytest.mark.parametrize("slug", NOT_ALLOWED)
def test_non_whitelisted_models_are_rejected(slug):
    with pytest.raises(FreeOnlyViolation) as info:
        pick_model(slug)
    assert info.value.upstream == BY_SLUG[slug].upstream_model


def test_judgement_uses_provider_and_upstream_not_slug():
    # 同一个 slug 位置，把上游换成非 :free 的 ID → 必须判定为不合规
    fake_spec = ModelSpec("openrouter/glm-5.3-free", "伪装", "openrouter", "OpenRouter",
                          "z-ai/glm-5.3", "openai_compat", True, "", True, "")
    assert is_free_only(fake_spec) is False
    # 上游 ID 正确但 provider 不是 openrouter → 也不合规（禁止跨厂商）
    cross = ModelSpec("openrouter/glm-5.3-free", "跨厂商", "groq", "Groq",
                      "z-ai/glm-5.3:free", "openai_compat", True, "", True, "")
    assert is_free_only(cross) is False
    # 未标记零价 → 不合规
    paid_like = ModelSpec("openrouter/glm-5.3-free", "未标零价", "openrouter", "OpenRouter",
                          "z-ai/glm-5.3:free", "openai_compat", False, "", False, "")
    assert is_free_only(paid_like) is False


def test_api_blocks_non_whitelist_even_with_confirm_paid(user_factory):
    user = user_factory()
    cid = _conv(user)
    for slug in ("openai/gpt-4o", "openrouter/auto", "openrouter/free", "groq/gpt-oss-120b"):
        res = user["client"].post(
            "/api/v1/chat/stream",
            json={"conversation_id": cid, "content": "你好", "model_slug": slug, "confirm_paid": True},
            headers=user["w"],
        )
        assert res.status_code == 403, (slug, res.status_code)
        detail = res.json()["detail"]
        assert detail["type"] == "free_only_violation"
        assert detail["model"] == slug
        assert detail["allowed"] == list(FREE_ONLY_SLUGS)


def test_api_allows_whitelisted_model(user_factory):
    user = user_factory()
    cid = _conv(user)
    with user["client"].stream("POST", "/api/v1/chat/stream",
                               json={"conversation_id": cid, "content": "问候",
                                     "model_slug": "openrouter/gemma-4-31b-free"},
                               headers=user["w"]) as res:
        assert res.status_code == 200
        events = [json.loads(line[6:]) for line in res.iter_lines() if line.startswith("data: ")]
    text = "".join(e.get("text", "") for e in events if e["type"] == "delta")
    assert text.strip()


def test_no_legacy_fallback_helpers_remain():
    """受控策略仍然只在白名单内：旧的重试+跨厂商备用入口必须不存在。"""
    assert not hasattr(svc, "backup_for"), "跨厂商备用必须已删除"
    assert not hasattr(svc, "stream_with_fallback"), "旧的重试+fallback 入口必须已删除"
    assert hasattr(svc, "stream_model_controlled")
    assert (svc.MAX_POSTS_PER_MESSAGE, svc.MAX_ATTEMPTS_PER_MODEL) == (3, 2)


def _drain(agen):
    async def run():
        seen = []
        async for chunk in agen:
            seen.append(chunk)
        return seen
    return asyncio.run(run())


def _fake_stream(calls: list[str], behaviour):
    """假上游：按第几次调用返回 ok / 429 / 402 / 401 / 403 / 400 / 5xx / connect / 超时 / 中断。

    异常类型与 client._http_error / _transport_error 的真实分类一致，绝不发真实请求。
    """
    import httpx

    from app.llm.client import StreamChunk

    async def fake(spec, messages, timeout=90.0):
        calls.append(spec.slug)
        mode = behaviour(spec, len(calls))
        if mode == "quota":
            raise RateLimitError(429, "free model daily limit reached")
        if mode == "payment":
            raise PaymentRequiredError(402, "insufficient credits")
        if mode == "auth":
            raise UpstreamAuthError(401, "invalid api key")
        if mode == "forbidden":
            raise UpstreamAuthError(403, "no permission for this model")
        if mode == "bad_request":
            raise UpstreamRequestError(400, "bad payload")
        if mode == "server":
            raise UpstreamServerError(503, "service unavailable")
        if mode == "connect":
            raise UpstreamConnectError(httpx.ConnectError("connection refused"))
        if mode == "connect_timeout":
            raise UpstreamConnectError(httpx.ConnectTimeout("connect timeout"))
        if mode == "read_timeout":
            raise UpstreamOutcomeUnknown(httpx.ReadTimeout("read timeout"), "读超时")
        if mode == "write_timeout":
            raise UpstreamOutcomeUnknown(httpx.WriteTimeout("write timeout"), "写超时")
        if mode == "partial":
            yield StreamChunk(delta="半句")
            raise UpstreamOutcomeUnknown(httpx.RemoteProtocolError("dropped"), "响应中断")
        yield StreamChunk(delta="可用回答", done=True)

    return fake


def test_controlled_chain_contains_only_free_whitelist():
    """备用链只能在三个白名单 :free 模型之间，顺序以指定模型开头。"""
    chain = svc.free_chain_for(BY_SLUG["openrouter/glm-5.3-free"])
    assert [s.slug for s in chain] == list(FREE_ONLY_SLUGS)
    assert all(is_free_only(s) for s in chain)
    assert all(s.upstream_model in FREE_ONLY_UPSTREAM for s in chain)


def test_quota_switches_to_next_free_model_once(monkeypatch):
    """D：429 不在原模型上重试，但允许一次受控切换到下一条免费白名单模型。"""
    calls: list[str] = []
    monkeypatch.setattr(svc, "stream_chat", _fake_stream(
        calls, lambda spec, n: "quota" if n == 1 else "ok"))
    trace = svc.CallTrace()
    chunks = _drain(svc.stream_model_controlled(
        BY_SLUG["openrouter/glm-5.3-free"], [{"role": "user", "content": "x"}], trace))
    assert "".join(c.delta for c in chunks) == "可用回答"
    assert calls == ["openrouter/glm-5.3-free", "openrouter/nemotron-3.5-lightning-free"]
    assert trace.posts == 2, "429 后只允许切换一次，不得重试原模型"
    assert trace.attempts_by_model == {"openrouter/glm-5.3-free": 1,
                                       "openrouter/nemotron-3.5-lightning-free": 1}
    assert trace.switched_from == "openrouter/glm-5.3-free"
    assert trace.used_slug == "openrouter/nemotron-3.5-lightning-free"
    assert any("rate_limited:429" in f for f in trace.failures)


def test_connect_failure_retries_same_model_then_switches_and_stops(monkeypatch):
    """D+E：只有"连接未建立"的失败允许同模型有限重试（≤2 次），总 POST 到 3 次立即停止。"""
    calls: list[str] = []
    monkeypatch.setattr(svc, "stream_chat", _fake_stream(calls, lambda spec, n: "connect"))
    trace = svc.CallTrace()
    with pytest.raises(UpstreamConnectError):
        _drain(svc.stream_model_controlled(
            BY_SLUG["openrouter/glm-5.3-free"], [{"role": "user", "content": "x"}], trace))
    assert calls == ["openrouter/glm-5.3-free", "openrouter/glm-5.3-free",
                     "openrouter/nemotron-3.5-lightning-free"]
    assert trace.posts == 3, "总 POST 不得超过 3"
    assert trace.attempts_by_model["openrouter/glm-5.3-free"] == 2, "同一模型最多 2 次"
    assert [r.seq for r in trace.records] == [1, 2, 3]


def test_connect_timeout_retries_same_model_once(monkeypatch):
    """ConnectTimeout 属"请求未发出"，允许同模型有限重试一次。"""
    calls: list[str] = []
    monkeypatch.setattr(svc, "stream_chat", _fake_stream(
        calls, lambda spec, n: "connect_timeout" if n == 1 else "ok"))
    trace = svc.CallTrace()
    chunks = _drain(svc.stream_model_controlled(
        BY_SLUG["openrouter/glm-5.3-free"], [{"role": "user", "content": "x"}], trace))
    assert "".join(c.delta for c in chunks) == "可用回答"
    assert calls == ["openrouter/glm-5.3-free", "openrouter/glm-5.3-free"]
    assert trace.posts == 2


@pytest.mark.parametrize("mode", ["read_timeout", "write_timeout"])
def test_read_and_write_timeout_are_outcome_unknown_no_retry_no_switch(monkeypatch, mode):
    """读/写超时可能已被上游处理：结果未知，不重试、不切换、只发 1 次 POST。"""
    calls: list[str] = []
    monkeypatch.setattr(svc, "stream_chat", _fake_stream(calls, lambda spec, n: mode))
    trace = svc.CallTrace()
    with pytest.raises(UpstreamOutcomeUnknown) as info:
        _drain(svc.stream_model_controlled(
            BY_SLUG["openrouter/glm-5.3-free"], [{"role": "user", "content": "x"}], trace))
    assert info.value.outcome == "outcome_unknown"
    assert calls == ["openrouter/glm-5.3-free"], "结果未知时绝不再发请求"
    assert trace.posts == 1
    assert trace.records[0].outcome == "outcome_unknown"
    assert trace.switched_from is None


def test_402_fail_fast_single_post_no_switch(monkeypatch):
    """402 是账户级问题：fail-fast，只 1 次 POST，不重试、不切换。"""
    calls: list[str] = []
    monkeypatch.setattr(svc, "stream_chat", _fake_stream(calls, lambda spec, n: "payment"))
    trace = svc.CallTrace()
    with pytest.raises(PaymentRequiredError) as info:
        _drain(svc.stream_model_controlled(
            BY_SLUG["openrouter/glm-5.3-free"], [{"role": "user", "content": "x"}], trace))
    assert info.value.status == 402
    assert calls == ["openrouter/glm-5.3-free"]
    assert trace.posts == 1 and trace.switched_from is None
    assert trace.records[0].status == 402 and trace.records[0].outcome == "failed"
    assert trace.records[0].switched is False


@pytest.mark.parametrize(("mode", "exc_type", "status"), [
    ("auth", UpstreamAuthError, 401),
    ("forbidden", UpstreamAuthError, 403),
    ("bad_request", UpstreamRequestError, 400),
])
def test_401_403_400_fail_fast_no_retry_no_switch(monkeypatch, mode, exc_type, status):
    """401/403/400：请求或凭据本身有问题，换模型无意义 → 不重试、不切换，原样上报状态码。"""
    calls: list[str] = []
    monkeypatch.setattr(svc, "stream_chat", _fake_stream(calls, lambda spec, n: mode))
    trace = svc.CallTrace()
    with pytest.raises(exc_type) as info:
        _drain(svc.stream_model_controlled(
            BY_SLUG["openrouter/glm-5.3-free"], [{"role": "user", "content": "x"}], trace))
    assert info.value.status == status
    assert calls == ["openrouter/glm-5.3-free"], "4xx 不得重试或切换模型"
    assert trace.posts == 1 and trace.switched_from is None


def test_5xx_retries_same_model_once_then_switches(monkeypatch):
    """5xx：同模型有限重试一次，仍失败可切下一条免费模型，总 POST 仍 ≤3。"""
    calls: list[str] = []
    monkeypatch.setattr(svc, "stream_chat", _fake_stream(calls, lambda spec, n: "server"))
    trace = svc.CallTrace()
    with pytest.raises(UpstreamServerError) as info:
        _drain(svc.stream_model_controlled(
            BY_SLUG["openrouter/glm-5.3-free"], [{"role": "user", "content": "x"}], trace))
    assert info.value.status == 503, "必须保留原始 HTTP 状态码"
    assert calls == ["openrouter/glm-5.3-free", "openrouter/glm-5.3-free",
                     "openrouter/nemotron-3.5-lightning-free"]
    assert trace.posts == 3
    assert trace.attempts_by_model["openrouter/glm-5.3-free"] == 2


def test_total_time_budget_stops_before_any_post(monkeypatch):
    """整条调用有总时间预算：预算耗尽时一个请求都不再发。"""
    calls: list[str] = []
    monkeypatch.setattr(svc, "stream_chat", _fake_stream(calls, lambda spec, n: "ok"))
    trace = svc.CallTrace()
    with pytest.raises(svc.ModelCallBudgetExceeded):
        _drain(svc.stream_model_controlled(
            BY_SLUG["openrouter/glm-5.3-free"], [{"role": "user", "content": "x"}], trace,
            budget_seconds=0.0))
    assert calls == [] and trace.posts == 0 and trace.records == []


def test_each_post_gets_its_own_trace_record(monkeypatch):
    """每次真实 POST 都有独立记录：序号、模型、状态、结果、是否切换、原始 usage、是否已输出。"""
    calls: list[str] = []
    monkeypatch.setattr(svc, "stream_chat", _fake_stream(
        calls, lambda spec, n: "quota" if n == 1 else "ok"))
    trace = svc.CallTrace()
    chunks = _drain(svc.stream_model_controlled(
        BY_SLUG["openrouter/glm-5.3-free"], [{"role": "user", "content": "x"}], trace))
    assert "".join(c.delta for c in chunks) == "可用回答"
    assert len(trace.records) == trace.posts == 2
    first, second = trace.records
    assert (first.seq, first.status, first.outcome, first.switched) == (1, 429, "failed", True)
    assert (second.seq, second.status, second.outcome, second.switched) == (2, 200, "ok", False)
    assert second.emitted_chars == 4
    detail = first.audit_detail()
    for token in ("seq=1/3", "model=openrouter/glm-5.3-free",
                  "upstream=z-ai/glm-5.3:free", "status=429", "outcome=failed", "switched=yes"):
        assert token in detail, detail
    assert "Bearer" not in detail and "sk-" not in detail


def test_total_posts_capped_at_three_from_any_start(monkeypatch):
    """E：无论从哪个白名单模型开始，总 POST 上限都是 3，不会试遍三个模型的 2 次。"""
    calls: list[str] = []
    monkeypatch.setattr(svc, "stream_chat", _fake_stream(calls, lambda spec, n: "connect"))
    trace = svc.CallTrace()
    with pytest.raises(Exception):
        _drain(svc.stream_model_controlled(
            BY_SLUG["openrouter/nemotron-3.5-lightning-free"], [{"role": "user", "content": "x"}], trace))
    assert trace.posts == 3 and len(calls) == 3
    assert calls == ["openrouter/nemotron-3.5-lightning-free",
                     "openrouter/nemotron-3.5-lightning-free",
                     "openrouter/glm-5.3-free"]


def test_partial_output_never_restarts_with_another_model(monkeypatch):
    """F：已经输出过内容后中断，必须保留内容并停止，不得用另一个模型从头重生成。"""
    calls: list[str] = []
    monkeypatch.setattr(svc, "stream_chat", _fake_stream(calls, lambda spec, n: "partial"))
    trace = svc.CallTrace()
    with pytest.raises(svc.PartialStreamError) as info:
        _drain(svc.stream_model_controlled(
            BY_SLUG["openrouter/glm-5.3-free"], [{"role": "user", "content": "x"}], trace))
    assert info.value.emitted_chars == 2
    assert calls == ["openrouter/glm-5.3-free"], "部分输出后绝不再请求任何模型"
    assert trace.posts == 1


def test_controlled_path_never_touches_paid_models(monkeypatch):
    """G：全部失败也只在白名单内绕，绝不出现任何付费模型。"""
    from app.llm.registry import MODELS

    paid = {m.slug for m in MODELS if not is_free_only(m)}
    calls: list[str] = []
    monkeypatch.setattr(svc, "stream_chat", _fake_stream(calls, lambda spec, n: "quota"))
    trace = svc.CallTrace()
    with pytest.raises(Exception):
        _drain(svc.stream_model_controlled(
            BY_SLUG["openrouter/glm-5.3-free"], [{"role": "user", "content": "x"}], trace))
    assert trace.posts == 3
    assert not (set(calls) & paid), f"出现付费模型调用：{set(calls) & paid}"
    assert all(is_free_only(BY_SLUG[s]) for s in calls)


def test_controlled_refuses_non_whitelist_before_any_http(monkeypatch):
    async def boom(spec, messages, timeout=90.0):
        raise AssertionError("不应发起任何上游请求")
        yield  # pragma: no cover

    monkeypatch.setattr(svc, "stream_chat", boom)
    with pytest.raises(FreeOnlyViolation):
        _drain(svc.stream_model_controlled(BY_SLUG["openai/gpt-4o"], [{"role": "user", "content": "x"}]))


# ---------- 最底层 client.stream_chat 自身的硬闸与地址防护 ----------

def test_stream_chat_gate_blocks_before_any_http(monkeypatch):
    """A：直接调用最底层 stream_chat 传非白名单模型 → 在构造 httpx 客户端之前就拒绝。"""
    from app.llm import client as cl

    hits: list[str] = []

    class TrapClient:  # 一旦被构造就说明已经准备发 HTTP 了
        def __init__(self, *args, **kwargs):
            hits.append("httpx.AsyncClient")

    monkeypatch.setattr(cl.httpx, "AsyncClient", TrapClient)
    async def run():
        async for _ in cl.stream_chat(BY_SLUG["openai/gpt-4o"], [{"role": "user", "content": "x"}]):
            pass
    with pytest.raises(FreeOnlyViolation):
        asyncio.run(run())
    assert hits == [], "非白名单模型不得走到建连接这一步"


@pytest.mark.parametrize("slug", NOT_ALLOWED)
def test_stream_chat_gate_blocks_every_non_whitelist_model(monkeypatch, slug):
    from app.llm import client as cl

    hits: list[str] = []

    class TrapClient:
        def __init__(self, *args, **kwargs):
            hits.append("httpx.AsyncClient")

    monkeypatch.setattr(cl.httpx, "AsyncClient", TrapClient)
    async def run():
        async for _ in cl.stream_chat(BY_SLUG[slug], [{"role": "user", "content": "x"}]):
            pass
    with pytest.raises(FreeOnlyViolation):
        asyncio.run(run())
    assert hits == [], slug


def test_stream_chat_gate_runs_before_key_lookup(monkeypatch):
    """即便 Key 也没配，非白名单模型也必须是白名单错误（而不是"未配置"）。"""
    from app.llm import client as cl

    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    async def run():
        async for _ in cl.stream_chat(BY_SLUG["openai/gpt-4o"], [{"role": "user", "content": "x"}]):
            pass
    with pytest.raises(FreeOnlyViolation):
        asyncio.run(run())


def test_production_rejects_base_url_override_before_any_http(monkeypatch):
    """B：生产环境任何人设了 OPENROUTER_BASE_URL 都不能把 Bearer 发到非官方地址。"""
    from app.llm import client as cl

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("OPENROUTER_BASE_URL", "https://evil.example/v1")
    hits: list[str] = []

    class TrapClient:
        def __init__(self, *args, **kwargs):
            hits.append("httpx.AsyncClient")

    monkeypatch.setattr(cl.httpx, "AsyncClient", TrapClient)
    with pytest.raises(cl.BaseUrlOverrideRejected):
        cl.base_url_for("openrouter")
    async def run():
        async for _ in cl.stream_chat(BY_SLUG["openrouter/glm-5.3-free"], [{"role": "user", "content": "x"}]):
            pass
    with pytest.raises(cl.BaseUrlOverrideRejected):
        asyncio.run(run())
    assert hits == [], "地址被拒时一个字节都不能发出去"


def test_production_default_is_official_https(monkeypatch):
    from app.llm import client as cl

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("OPENROUTER_BASE_URL", raising=False)
    url = cl.base_url_for("openrouter")
    assert url == "https://openrouter.ai/api/v1"
    assert url.startswith("https://")


def test_dev_rejects_external_host_but_allows_loopback(monkeypatch):
    """开发/测试只允许回环地址（本地 stub），任意外部主机同样被拒。"""
    from app.llm import client as cl

    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("OPENROUTER_BASE_URL", "https://evil.example/v1")
    with pytest.raises(cl.BaseUrlOverrideRejected):
        cl.base_url_for("openrouter")
    for ok in ("http://127.0.0.1:8899/v1", "http://localhost:8899/v1", "http://[::1]:8899/v1"):
        monkeypatch.setenv("OPENROUTER_BASE_URL", ok)
        assert cl.base_url_for("openrouter") == ok.rstrip("/")


def test_no_runtime_switch_can_disable_the_whitelist():
    """生产代码里不存在关闭白名单的运行时开关：不认环境变量，也没有可调函数。"""
    import pathlib

    backend = pathlib.Path(__file__).resolve().parent.parent
    for rel in ("app/llm/service.py", "app/routers/chat.py", "app/routers/knowledge.py"):
        text = (backend / rel).read_text(encoding="utf-8")
        assert "FREE_ONLY_ENFORCED" not in text, f"{rel} 仍存在可关闭白名单的环境变量"
    assert not hasattr(svc, "free_only_enforced")
    # 即便环境里塞了历史上出现过的开关值，白名单依然生效
    os.environ["FREE_ONLY_ENFORCED"] = "0"
    try:
        with pytest.raises(FreeOnlyViolation):
            pick_model("openai/gpt-4o")
        assert is_free_only(BY_SLUG["openrouter/glm-5.3-free"]) is True
    finally:
        os.environ.pop("FREE_ONLY_ENFORCED", None)


# ---------- 验收脚本（tools/free-model-live-check.py）不得绕过白名单 ----------

@pytest.fixture(scope="module")
def live_check():
    """把验收脚本当模块载入（文件名带连字符，不能直接 import）。"""
    import importlib.util
    import pathlib

    path = pathlib.Path(__file__).resolve().parent.parent.parent / "tools" / "free-model-live-check.py"
    spec = importlib.util.spec_from_file_location("free_model_live_check", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_live_check_chain_is_only_whitelisted(live_check):
    assert live_check.FREE_CHAIN == list(FREE_ONLY_SLUGS)
    for spec in live_check.resolve_chain():
        assert is_free_only(spec) is True
        assert spec.upstream_model in FREE_ONLY_UPSTREAM


@pytest.mark.parametrize("bad", ["openrouter/free", "openai/gpt-4o", "groq/gpt-oss-120b", "不存在/模型"])
def test_live_check_refuses_bad_chain_without_any_http(live_check, monkeypatch, bad):
    called: list[str] = []

    async def boom(spec, messages, timeout=90.0):  # pragma: no cover
        called.append(spec.slug)
        raise AssertionError("不应发出任何上游请求")
        yield

    monkeypatch.setattr(live_check, "stream_chat", boom)
    with pytest.raises(SystemExit) as info:
        live_check.resolve_chain([bad])
    assert "拒绝执行" in str(info.value)
    assert called == []


def test_live_check_try_model_blocks_whitelist_violation(live_check, monkeypatch):
    called: list[str] = []

    async def boom(spec, messages, timeout=90.0):  # pragma: no cover
        called.append(spec.slug)
        raise AssertionError("不应发出任何上游请求")
        yield

    monkeypatch.setattr(live_check, "stream_chat", boom)
    with pytest.raises(SystemExit):
        asyncio.run(live_check.try_model(BY_SLUG["openai/gpt-4o"], "hi"))
    assert called == []


def test_live_check_main_aborts_before_key_check_on_bad_chain(live_check, monkeypatch):
    hits: list[str] = []
    monkeypatch.setattr(live_check, "FREE_CHAIN", ["openrouter/free"])
    monkeypatch.setattr(live_check, "key_status", lambda: hits.append("key_status") or {})
    with pytest.raises(SystemExit):
        asyncio.run(live_check.main())
    assert hits == [], "白名单不合规时不应发任何请求（连读 key 状态的请求也不发）"


def test_live_check_stops_after_first_model_failure(live_check, monkeypatch, tmp_path):
    """一次性验收脚本：每模型一次 POST、失败即停，绝不自动切到下一条免费模型。"""
    called: list[str] = []

    async def fake_try(spec, prompt):
        called.append(spec.slug)
        return {"slug": spec.slug, "ok": False, "chars": 0, "error": "HTTP 429",
                "usage": {}, "latency_ms": 1, "text": ""}

    monkeypatch.setattr(live_check, "ROOT", tmp_path)          # 证据只写临时目录，不落仓库
    monkeypatch.setattr(live_check, "key_status", lambda: {})
    monkeypatch.setattr(live_check, "try_model", fake_try)
    rc = asyncio.run(live_check.main())
    assert rc == 2
    assert called == ["openrouter/glm-5.3-free"], "首个模型失败后不得再尝试后面的模型"


def test_live_check_key_status_uses_base_url_for(live_check, monkeypatch):
    """key_status 必须走统一地址构造，不能硬编码官方 URL 绕过 base_url_for。"""
    seen: list[str] = []

    class FakeResp:
        status_code = 200

        def json(self):
            return {"data": {"label": "masked", "usage": 0, "limit": 0,
                             "free_model_daily_requests": {}, "is_free_tier": True}}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, url, headers=None):
            seen.append(url)
            assert headers["Authorization"].startswith("Bearer ")
            return FakeResp()

    monkeypatch.setattr(live_check, "base_url_for", lambda provider: "https://example.invalid/api/v1")
    monkeypatch.setattr(live_check.httpx, "Client", FakeClient)
    out = live_check.key_status()
    assert out["is_free_tier"] is True
    assert seen == ["https://example.invalid/api/v1/key"], "地址必须由 base_url_for 拼出"

    import pathlib
    src = pathlib.Path(live_check.__file__).read_text(encoding="utf-8")
    assert 'c.get("https://openrouter.ai/api/v1/key"' not in src, "不得硬编码官方 URL 绕过地址逻辑"


@pytest.mark.parametrize("env", ["", "prod", "Production", "production ", "staging", "develop", "1"])
def test_address_override_fail_closed_on_unknown_environment(monkeypatch, env):
    """B：环境变量缺失/拼写错误/未知值时，BASE_URL 覆盖必须被拒绝，且一个字节都不发出。"""
    from app.llm import client as cl

    if env == "":
        monkeypatch.delenv("ENVIRONMENT", raising=False)
    else:
        monkeypatch.setenv("ENVIRONMENT", env)
    monkeypatch.setenv("OPENROUTER_BASE_URL", "http://127.0.0.1:8899/v1")

    with pytest.raises(cl.BaseUrlOverrideRejected):
        cl.base_url_for("openrouter")

    hits: list[str] = []

    class TrapClient:
        def __init__(self, *args, **kwargs):
            hits.append("httpx.AsyncClient")

    monkeypatch.setattr(cl.httpx, "AsyncClient", TrapClient)

    async def run():
        async for _ in cl.stream_chat(BY_SLUG["openrouter/glm-5.3-free"],
                                      [{"role": "user", "content": "x"}]):
            pass

    with pytest.raises(cl.BaseUrlOverrideRejected):
        asyncio.run(run())
    assert hits == [], f"ENVIRONMENT={env!r} 时不得建立连接"
