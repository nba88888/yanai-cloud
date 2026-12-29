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

from app.llm.registry import PROVIDERS, ModelSpec, is_free_class


class ModelNotConfigured(RuntimeError):
    def __init__(self, provider_label: str, key_env: str):
        super().__init__(f"{provider_label} 未配置 API Key（服务端环境变量 {key_env}），该模型暂不可用")
        self.provider_label = provider_label
        self.key_env = key_env


class UpstreamError(RuntimeError):
    def __init__(self, status: int, detail: str):
        super().__init__(f"上游返回 {status}：{detail[:200]}")
        self.status = status


class FreeQuotaError(UpstreamError):
    """免费额度不足 / 限流 / 余额为负：明确报错，绝不自动切到收费模型。"""

    def __init__(self, status: int, detail: str):
        if status == 402:
            reason = "账户额度不足或余额为负（HTTP 402）"
        else:
            reason = "免费额度已用完或触发限流（HTTP 429）"
        super().__init__(status, detail)
        self.message = (
            f"{reason}。本平台不会自动切换到任何收费模型；"
            f"请稍后重试（免费额度按天重置），或显式选择其他模型。上游原文：{detail[:160]}"
        )
        self.args = (self.message,)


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
    key = api_key_for(spec.provider)
    if key is None:
        raise ModelNotConfigured(PROVIDERS[spec.provider]["label"], PROVIDERS[spec.provider]["key_env"])

    url = f"{base_url_for(spec.provider)}/chat/completions" if spec.adapter == "openai_compat" else f"{base_url_for(spec.provider)}/v1/messages"
    body = _payload(spec, messages, stream=True)

    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=15.0)) as client:
        async with client.stream("POST", url, headers=_headers(spec, key), json=body) as res:
            if res.status_code >= 400:
                detail = (await res.aread()).decode("utf-8", "ignore")
                if res.status_code in (429, 402) and is_free_class(spec):
                    raise FreeQuotaError(res.status_code, detail)
                raise UpstreamError(res.status_code, detail)
            usage = Usage(source="missing")  # 厂商没给 usage 就保持 missing，绝不冒充 provider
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

