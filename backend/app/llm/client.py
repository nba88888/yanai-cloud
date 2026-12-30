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

import httpx

from app.llm.registry import PROVIDERS, ModelSpec, requires_key


class ModelNotConfigured(RuntimeError):
    def __init__(self, provider_label: str, key_env: str):
        super().__init__(f"{provider_label} 未配置 API Key（服务端环境变量 {key_env}），该模型暂不可用")
        self.provider_label = provider_label
        self.key_env = key_env


class UpstreamError(RuntimeError):
    """上游真实返回的错误。402/429 是免费额度与限流的正常反馈，必须原样讲清楚，不许含糊。"""

    def __init__(self, status: int, detail: str, retry_after: str | None = None):
        super().__init__(f"上游返回 {status}：{detail[:200]}")
        self.status = status
        self.detail = detail[:400]
        self.retry_after = retry_after
        low = detail.lower()
        # 额度/限流类错误：402 付款/额度、429 限流、以及厂商用 503 + Retry-After 表达"免费池子被占满"
        self.is_quota = (
            status in (402, 429)
            or (status in (503, 509) and ("limit" in low or "quota" in low or "capacity" in low))
        )

    @property
    def retryable(self) -> bool:
        """额度/限流不重试：重试只会继续烧免费额度，还可能把用户绕进付费模型。"""
        return not self.is_quota

    def friendly(self) -> str:
        wait = f"上游建议 {self.retry_after} 秒后再试。" if self.retry_after else ""
        if self.status == 402:
            return f"免费额度已用尽（上游 402 Payment Required），本次未产生任何付费调用。{wait}".strip()
        if self.status == 429:
            return f"免费模型限流（上游 429 Too Many Requests），请稍后重试或换用其它免费模型。{wait}".strip()
        if self.status in (503, 509) and self.is_quota:
            return (
                f"免费通道当前已满载/被限流（上游 {self.status}：{self.detail[:120]}），"
                f"本次未产生任何付费调用，也不会自动改调付费模型。{wait}"
            ).strip()
        if self.status in (401, 403):
            return f"密钥无效或无权限（上游 {self.status}）。请检查服务端环境变量里的 Key。"
        if self.status == 413:
            return "请求内容超出该免费通道的长度上限（上游 413）。请缩短输入或换用上下文更大的免费模型。"
        if self.status >= 500:
            return f"厂商服务暂时异常（上游 {self.status}），与费用无关，可稍后重试。"
        return f"上游返回 {self.status}：{self.detail[:160]}"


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


def base_url_for(provider: str) -> str:
    # 允许用 *_BASE_URL 覆盖（测试指向本地 stub，生产指向真实厂商）
    override = os.environ.get(f"{provider.upper()}_BASE_URL")
    return (override or PROVIDERS[provider]["base_url"]).rstrip("/")


def api_key_for(provider: str) -> str | None:
    key_env = PROVIDERS[provider].get("key_env") or ""
    if not key_env:
        return None
    key = os.environ.get(key_env, "").strip()
    return key or None


def keyless_channels_disabled() -> bool:
    """是否关闭"免密钥免费通道"。

    匿名免费接口依赖公网可用性与对方限流，企业内网、离线环境或想强制"没有 Key 就明确不可用"
    的场景可以设置 YANAI_DISABLE_KEYLESS=1 关掉它，此时目录会如实显示为未连接。
    """
    return os.environ.get("YANAI_DISABLE_KEYLESS", "").strip().lower() in {"1", "true", "yes", "on"}


def provider_ready(provider: str) -> bool:
    """不需要密钥的厂商（官方匿名免费接口）视为就绪；需要密钥的必须有 Key。"""
    if not requires_key(provider):
        return not keyless_channels_disabled()
    return api_key_for(provider) is not None


def configured_models() -> dict[str, bool]:
    return {p: provider_ready(p) for p in PROVIDERS}


def _payload(spec: ModelSpec, messages: list[dict], stream: bool) -> dict:
    if spec.adapter == "anthropic":
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        convo = [m for m in messages if m["role"] != "system"]
        body = {"model": spec.upstream_model, "max_tokens": 2048, "messages": convo, "stream": stream}
        if system:
            body["system"] = system
        return body
    return {"model": spec.upstream_model, "messages": messages, "stream": stream}


def _headers(spec: ModelSpec, key: str | None) -> dict[str, str]:
    if spec.adapter == "anthropic":
        return {
            "x-api-key": key or "",
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return headers


async def stream_chat(spec: ModelSpec, messages: list[dict], timeout: float = 90.0) -> AsyncIterator[StreamChunk]:
    key = api_key_for(spec.provider)
    if requires_key(spec.provider) and key is None:
        raise ModelNotConfigured(PROVIDERS[spec.provider]["label"], PROVIDERS[spec.provider]["key_env"])
    if not requires_key(spec.provider) and keyless_channels_disabled():
        raise ModelNotConfigured(PROVIDERS[spec.provider]["label"], "YANAI_DISABLE_KEYLESS")

    url = f"{base_url_for(spec.provider)}/chat/completions" if spec.adapter == "openai_compat" else f"{base_url_for(spec.provider)}/v1/messages"
    body = _payload(spec, messages, stream=True)

    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=15.0)) as client:
        async with client.stream("POST", url, headers=_headers(spec, key), json=body) as res:
            if res.status_code >= 400:
                detail = (await res.aread()).decode("utf-8", "ignore")
                raise UpstreamError(res.status_code, detail, res.headers.get("retry-after"))
            usage = Usage()
            raw_model = None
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
                        break
                else:
                    if line.startswith("data:"):
                        data = line[5:].strip()
                    else:
                        data = line.strip()
                    if data == "[DONE]":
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
            yield StreamChunk(usage=usage, done=True, raw_model=raw_model if spec.adapter == "openai_compat" else None)

