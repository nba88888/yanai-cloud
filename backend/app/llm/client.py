"""统一模型适配层：openai_compat 与 anthropic 两种协议，流式逐块返回。

设计约束（对应总任务书第四阶段）：
- API Key 只从服务端环境变量读取，绝不下发前端。
- 未配置 Key 的厂商不发起任何请求，直接标记未连接。
- 不伪造用量：厂商没返回 usage 就记 null，并写明来源。
"""

import json
import os
from dataclasses import dataclass, field
from typing import AsyncIterator
from urllib.parse import urlparse

import httpx

from app.llm.registry import PROVIDERS, FreeOnlyViolation, ModelSpec, is_free_only


class ModelNotConfigured(RuntimeError):
    def __init__(self, provider_label: str, key_env: str):
        super().__init__(f"{provider_label} 未配置 API Key（服务端环境变量 {key_env}），该模型暂不可用")
        self.provider_label = provider_label
        self.key_env = key_env


class UpstreamError(RuntimeError):
    """上游错误基类：用三个标记描述受控策略，由 service 决定是否重试/切换。

    - outcome：failed（已确认失败）/ outcome_unknown（无法确认上游是否已处理）
    - retryable：是否允许在**同一模型**上有限重试
    - switchable：是否允许切到下一条免费白名单模型
    """

    kind = "upstream_error"
    outcome = "failed"
    retryable = False
    switchable = False

    def __init__(self, status: int | None, detail: str):
        self.status = status
        self.detail = (detail or "")[:200]
        super().__init__(f"{self.kind} status={status} {self.detail}")

    @property
    def user_message(self) -> str:
        label = f"HTTP {self.status}" if self.status else "无 HTTP 状态"
        return f"上游调用失败（{label}）：{self.detail[:160] or '（无正文）'}"


class RateLimitError(UpstreamError):
    """HTTP 429：限流 / 免费额度用完。不重试原模型，允许切下一条免费白名单模型。"""

    kind = "rate_limited"
    switchable = True

    def __init__(self, status: int = 429, detail: str = ""):
        super().__init__(status or 429, detail)

    @property
    def user_message(self) -> str:
        return (
            "免费额度已用完或触发限流（HTTP 429）。本平台不会自动切换到任何收费模型；"
            "可稍后重试（免费额度按天重置），或显式选择其他免费白名单模型。上游原文："
            + (self.detail[:160] or "（无正文）")
        )


class PaymentRequiredError(UpstreamError):
    """HTTP 402：账户余额/信用额度/支付状态异常。账户级问题，fail-fast：不重试、不换模型。"""

    kind = "payment_required"

    def __init__(self, status: int = 402, detail: str = ""):
        super().__init__(status or 402, detail)

    @property
    def user_message(self) -> str:
        return (
            "账户余额或信用额度异常（HTTP 402）。这是账户级问题，换一个免费模型也不会改善，"
            "因此立即停止：未重试、未切换模型，也绝不会切到收费模型。请先处理账户额度。上游原文："
            + (self.detail[:160] or "（无正文）")
        )


class UpstreamAuthError(UpstreamError):
    """HTTP 401/403：认证或权限问题。fail-fast：不重试、不换模型。"""

    kind = "upstream_auth"

    @property
    def user_message(self) -> str:
        return (
            f"上游拒绝认证或无权限（HTTP {self.status}）：服务端 Key 可能无效、已过期，或没有该模型权限。"
            "已立即停止：未重试、未切换模型，也不会切到收费模型。上游原文："
            + (self.detail[:160] or "（无正文）")
        )


class UpstreamRequestError(UpstreamError):
    """其他 4xx（含 400）：请求本身被上游认为不合法。fail-fast：不重试、不换模型。"""

    kind = "upstream_request"

    @property
    def user_message(self) -> str:
        return (
            f"上游认为请求本身不合法（HTTP {self.status}）：换一个模型通常同样会失败，"
            "因此已立即停止，未重试、未切换模型。上游原文："
            + (self.detail[:160] or "（无正文）")
        )


class UpstreamServerError(UpstreamError):
    """HTTP 5xx：上游服务端错误。允许同模型有限重试一次，仍失败可切下一条免费模型。"""

    kind = "upstream_5xx"
    retryable = True
    switchable = True

    @property
    def user_message(self) -> str:
        return (
            f"上游服务端错误（HTTP {self.status}）。已按受控策略做过有限重试；仍失败时不会切到任何收费模型。"
            "上游原文：" + (self.detail[:160] or "（无正文）")
        )


class UpstreamConnectError(UpstreamError):
    """连接建立阶段失败（ConnectError / ConnectTimeout / PoolTimeout）：请求未发出，允许有限重试。"""

    kind = "upstream_connect"
    retryable = True
    switchable = True

    def __init__(self, cause: BaseException | None = None):
        name = type(cause).__name__ if cause is not None else "ConnectError"
        super().__init__(None, f"连接建立失败（{name}），可确认请求未被上游处理")

    @property
    def user_message(self) -> str:
        return "连接上游失败（请求未发出）。已按受控策略做过有限重试；仍失败时不会切到任何收费模型。"


class UpstreamOutcomeUnknown(UpstreamError):
    """结果未知：读/写超时、响应中断、未分类异常。上游可能已处理并计费 → 不重试、不切换。"""

    kind = "outcome_unknown"
    outcome = "outcome_unknown"

    def __init__(self, cause: BaseException | None = None, note: str = ""):
        name = type(cause).__name__ if cause is not None else "StreamInterrupted"
        super().__init__(None, f"{name}{'：' + note if note else ''}")
        self.cause_name = name

    @property
    def user_message(self) -> str:
        return (
            f"上游结果未知（{self.detail[:120]}）：无法确认请求是否已被上游处理，可能已发生重复消耗。"
            "为避免重复消费，本次不重试、不切换模型，直接停止。"
        )


# 兼容旧导入：429 限流的历史类名。402 已拆成 PaymentRequiredError，不再混为一类。
FreeQuotaError = RateLimitError


def _http_error(status: int, detail: str) -> UpstreamError:
    """HTTP 状态码 → 受控策略分类。429 与 402 是两个不同的类，不共用分支。"""
    if status == 429:
        return RateLimitError(status, detail)
    if status == 402:
        return PaymentRequiredError(status, detail)
    if status in (401, 403):
        return UpstreamAuthError(status, detail)
    if 400 <= status < 500:
        return UpstreamRequestError(status, detail)
    return UpstreamServerError(status, detail)


def _transport_error(exc: httpx.HTTPError) -> UpstreamError:
    """httpx 异常 → 受控策略分类。

    只有明确"连接尚未建立"的失败（ConnectError / ConnectTimeout / PoolTimeout）才允许重试；
    读/写超时与响应中断都可能已经被上游处理，一律按结果未知处理：不重试、不切换。
    """
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)):
        return UpstreamConnectError(exc)
    if isinstance(exc, (httpx.ReadTimeout, httpx.WriteTimeout)):
        return UpstreamOutcomeUnknown(exc, "超时，上游可能已处理")
    return UpstreamOutcomeUnknown(exc, "连接中断，上游可能已处理")


@dataclass
class Usage:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    source: str = "provider"  # provider / missing


@dataclass
class StreamChunk:
    delta: str = ""
    usage: Usage = field(default_factory=Usage)
    raw_model: str | None = None
    done: bool = False


class BaseUrlOverrideRejected(RuntimeError):
    """地址覆盖被拒绝：生产环境只允许官方 HTTPS 上游，开发/测试只允许回环地址。"""


# 开发/测试允许把请求指向本机 stub；只认回环地址，绝不认任意外部主机
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

# 只有这几个明确取值才算"开发/测试"；其余一切（production、缺失、拼错、未知）一律按生产处理
_OVERRIDE_ALLOWED_ENVS = frozenset({"development", "dev", "test", "testing"})


def _env_name() -> str:
    return os.environ.get("ENVIRONMENT", "").strip().lower()


def _override_allowed() -> bool:
    """地址覆盖是否允许：fail-closed。环境变量缺失/拼错/未知值都不允许覆盖。"""
    return _env_name() in _OVERRIDE_ALLOWED_ENVS


def base_url_for(provider: str) -> str:
    """解析厂商地址：官方 HTTPS 为准，地址覆盖按环境严格隔离（fail-closed）。

    - 官方地址必须是 HTTPS，否则直接拒绝；
    - 只有 ENVIRONMENT ∈ {development, dev, test, testing} 才允许覆盖，且只能指向回环地址；
    - production、环境变量缺失、拼写错误、未知值：任何 <PROVIDER>_BASE_URL 覆盖一律拒绝，
      携带 Bearer Key 的请求只能打到官方 HTTPS 上游。
    """
    official = PROVIDERS[provider]["base_url"].rstrip("/")
    if not official.startswith("https://"):
        raise BaseUrlOverrideRejected(f"{provider} 的官方地址不是 HTTPS，拒绝使用：{official}")
    override = os.environ.get(f"{provider.upper()}_BASE_URL", "").strip()
    if not override:
        return official
    env_key = f"{provider.upper()}_BASE_URL"
    if not _override_allowed():
        raise BaseUrlOverrideRejected(
            f"当前 ENVIRONMENT={_env_name() or '(未设置)'} 不允许用 {env_key} 覆盖厂商地址："
            f"只有 development/dev/test/testing 才可指向本机回环，其余一律必须使用官方 HTTPS 上游 {official}"
        )
    parsed = urlparse(override)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or host not in _LOOPBACK_HOSTS:
        raise BaseUrlOverrideRejected(
            f"{env_key} 只允许指向本机回环地址（127.0.0.1 / localhost / ::1），拒绝 {override}"
        )
    return override.rstrip("/")


def api_key_for(provider: str) -> str | None:
    key = os.environ.get(PROVIDERS[provider]["key_env"], "").strip()
    return key or None


def configured_models() -> dict[str, bool]:
    return {p: api_key_for(p) is not None for p in PROVIDERS}


def _payload(spec: ModelSpec, messages: list[dict], stream: bool) -> dict:
    if spec.adapter == "anthropic":
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        convo = [m for m in messages if m["role"] != "system"]
        body = {"model": spec.upstream_model, "max_tokens": 2048, "messages": convo, "stream": stream}
        if system:
            body["system"] = system
        return body
    return {"model": spec.upstream_model, "messages": messages, "stream": stream}


def _headers(spec: ModelSpec, key: str) -> dict[str, str]:
    if spec.adapter == "anthropic":
        return {
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
    return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}


async def stream_chat(spec: ModelSpec, messages: list[dict], timeout: float = 90.0) -> AsyncIterator[StreamChunk]:
    # 最底层硬闸：非白名单模型在发出任何 HTTP 请求之前就被拒绝。
    # 放在读 Key、建 URL、建 httpx 客户端之前，确保不会把 Bearer 头发出去。
    if not is_free_only(spec):
        raise FreeOnlyViolation(spec.slug, spec.provider, spec.upstream_model)
    key = api_key_for(spec.provider)
    if key is None:
        raise ModelNotConfigured(PROVIDERS[spec.provider]["label"], PROVIDERS[spec.provider]["key_env"])

    url = f"{base_url_for(spec.provider)}/chat/completions" if spec.adapter == "openai_compat" else f"{base_url_for(spec.provider)}/v1/messages"
    body = _payload(spec, messages, stream=True)

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=15.0)) as client:
            async with client.stream("POST", url, headers=_headers(spec, key), json=body) as res:
                if res.status_code >= 400:
                    try:
                        detail = (await res.aread()).decode("utf-8", "ignore")
                    except Exception:  # noqa: BLE001 - 读错误正文失败不能掩盖状态码
                        detail = ""
                    raise _http_error(res.status_code, detail)
                usage = Usage(source="missing")  # 厂商没给 usage 就保持 missing，绝不冒充 provider
                raw_model = None
                # 只有真正看到协议规定的结束标记才算正常结束：
                # openai_compat 必须收到 [DONE]，anthropic 必须收到 message_stop。
                # EOF 提前结束（上游断开/网关截断）一律按响应中断处理，不得伪装成功。
                finished = False
                async for line in res.aiter_lines():
                    if not line:
                        continue
                    if spec.adapter == "anthropic":
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        try:
                            evt = json.loads(data)
                        except json.JSONDecodeError:
                            continue
                        if evt.get("type") == "content_block_delta":
                            text = (evt.get("delta") or {}).get("text") or ""
                            if text:
                                yield StreamChunk(delta=text)
                        elif evt.get("type") == "message_start":
                            u = (evt.get("message") or {}).get("usage") or {}
                            usage.prompt_tokens = u.get("input_tokens")
                            usage.source = "provider" if u else "missing"
                        elif evt.get("type") == "message_delta":
                            u = evt.get("usage") or {}
                            if u.get("output_tokens") is not None:
                                usage.completion_tokens = u["output_tokens"]
                        elif evt.get("type") == "message_stop":
                            finished = True
                            break
                    else:
                        if line.startswith("data:"):
                            data = line[5:].strip()
                        else:
                            data = line.strip()
                        if data == "[DONE]":
                            finished = True
                            break
                        try:
                            evt = json.loads(data)
                        except json.JSONDecodeError:
                            continue
                        raw_model = evt.get("model")
                        choices = evt.get("choices") or []
                        for ch in choices:
                            text = (ch.get("delta") or {}).get("content") or ""
                            if text:
                                yield StreamChunk(delta=text)
                        if evt.get("usage"):
                            u = evt["usage"]
                            usage.prompt_tokens = u.get("prompt_tokens")
                            usage.completion_tokens = u.get("completion_tokens")
                            usage.source = "provider"
                if not finished:
                    # 上游已经返回 200 并发出了内容，但在结束标记前关闭：结果未知，可能已计费
                    mark = "message_stop" if spec.adapter == "anthropic" else "[DONE]"
                    raise UpstreamOutcomeUnknown(None, f"{spec.adapter} 流在 {mark} 之前结束（EOF）")
                yield StreamChunk(usage=usage, done=True, raw_model=raw_model if spec.adapter == "openai_compat" else None)
    except httpx.HTTPError as exc:
        raise _transport_error(exc) from exc

