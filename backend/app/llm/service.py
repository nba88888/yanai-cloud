"""模型路由、重试、备用模型与用量记账。"""

import asyncio
import time
from dataclasses import dataclass
from typing import AsyncIterator

import httpx
from sqlalchemy.orm import Session as OrmSession

from app.llm.client import ModelNotConfigured, StreamChunk, UpstreamError, api_key_for, stream_chat
from app.llm.registry import BY_SLUG, MODELS, PROVIDERS, ModelSpec
from app.models import ModelUsage
from app.sessions import utcnow


class StreamInterrupted(RuntimeError):
    """已经向客户端吐出部分内容后上游中断。

    这时绝不能重试：重试会把同样的前缀再发一遍（内容重复），也会产生第二次付费调用。
    """


@dataclass
class RouteResult:
    spec: ModelSpec
    fallback_from: str | None = None


def pick_model(requested: str | None, task: str | None = None) -> RouteResult:
    """手动指定优先；auto 时按任务类型挑一个已配置的模型。"""
    if requested and requested not in ("auto", ""):
        spec = BY_SLUG.get(requested)
        if spec is None:
            raise KeyError(requested)
        return RouteResult(spec)
    # 自动路由：只挑已配置 Key 的模型，绝不假装可用
    candidates = {
        "fast": ["groq/llama-3-3-70b", "google/gemini-2.0-flash", "openai/gpt-4o-mini"],
        "reasoning": ["anthropic/claude-3-5-haiku", "openai/gpt-4o", "deepseek/deepseek-chat"],
        "long": ["google/gemini-2.0-flash", "moonshot/moonshot-v1-8k", "openai/gpt-4o-mini"],
    }.get(task or "fast", [])
    for slug in candidates:
        spec = BY_SLUG[slug]
        if api_key_for(spec.provider):
            return RouteResult(spec)
    for spec in MODELS:
        if api_key_for(spec.provider):
            return RouteResult(spec)
    raise ModelNotConfigured("全部厂商", "OPENAI_API_KEY / GROQ_API_KEY 等")


def backup_for(spec: ModelSpec) -> ModelSpec | None:
    """同一任务找一个不同厂商、已配置 Key 的备用模型（不跨模型伪装）。"""
    for candidate in MODELS:
        if candidate.provider != spec.provider and api_key_for(candidate.provider):
            return candidate
    return None


def build_messages(system_prompt: str | None, history: list[dict]) -> list[dict]:
    msgs = []
    if system_prompt:
        msgs.append({"role": "system", "content": system_prompt})
    msgs.extend(history)
    return msgs


def is_retryable(exc: Exception) -> bool:
    """只有“再试一次可能成功”的错误才重试/切换备用，避免给明确错误白烧一次付费调用。

    可重试：429 限流、408/409/425、5xx、网络与超时类错误。
    不重试：400/401/403/404/413/422 等配置或请求本身的问题——重试只会重复失败并多花一次钱。
    """
    if isinstance(exc, UpstreamError):
        status = exc.status
        return status in (408, 409, 425, 429) or status >= 500
    return isinstance(exc, (httpx.TransportError, httpx.TimeoutException))


async def stream_with_fallback(
    spec: ModelSpec,
    messages: list[dict],
    attempts: int = 2,
    retry_backoff: float = 0.5,
) -> AsyncIterator[tuple[StreamChunk, ModelSpec]]:
    """主模型失败按需重试；仍失败且有备用模型则切换，并在事件里说明。

    两条硬约束：
    1. 只有可重试错误才重试/切换（见 is_retryable）。
    2. 一旦已经向调用方吐出过内容，就不再重试也不再切换，直接抛 StreamInterrupted，
       否则用户会看到重复内容、厂商也会被计费两次。
    """
    last_error: Exception | None = None
    for attempt in range(attempts):
        emitted = 0
        try:
            async for chunk in stream_chat(spec, messages):
                if chunk.delta:
                    emitted += len(chunk.delta)
                yield chunk, spec
            return
        except ModelNotConfigured:
            raise
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if emitted:
                raise StreamInterrupted(
                    f"{spec.label} 在输出 {emitted} 字后中断，已停止重试以避免重复内容与重复计费"
                ) from exc
            if not is_retryable(exc):
                raise
            if attempt + 1 < attempts:
                await asyncio.sleep(retry_backoff * (attempt + 1))
                continue

    backup = backup_for(spec)
    if backup is None:
        raise last_error if last_error else RuntimeError("模型调用失败")
    # 先把失败原因交给调用方（用于给失败的模型记一条失败用量），再流备用模型的内容
    yield StreamChunk(delta="", failure=str(last_error)[:200]), backup
    async for chunk in stream_chat(backup, messages):
        yield chunk, backup


def record_usage(
    db: OrmSession,
    user_id: int,
    conversation_id: int | None,
    spec: ModelSpec,
    prompt_tokens: int | None,
    completion_tokens: int | None,
    usage_source: str,
    latency_ms: int,
    status: str,
    error: str | None = None,
    fallback_from: str | None = None,
) -> ModelUsage:
    row = ModelUsage(
        user_id=user_id,
        conversation_id=conversation_id,
        model_slug=spec.slug,
        provider=spec.provider,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        usage_source=usage_source,
        latency_ms=latency_ms,
        status=status,
        error=(error or "")[:255] or None,
        fallback_from=fallback_from,
        created_at=utcnow(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def model_catalog() -> list[dict]:
    """给前端的模型清单：Key 是否配置、免费额度说明都如实返回。"""
    out = []
    for spec in MODELS:
        provider = PROVIDERS[spec.provider]
        out.append({
            "slug": spec.slug,
            "label": spec.label,
            "provider": spec.provider,
            "provider_label": spec.provider_label,
            "configured": api_key_for(spec.provider) is not None,
            "free_tier": spec.free_tier,
            "note": spec.note,
            "docs": provider["docs"],
            "key_env": provider["key_env"],
        })
    return out


def provider_catalog() -> list[dict]:
    return [
        {
            "id": pid,
            "label": p["label"],
            "configured": api_key_for(pid) is not None,
            "key_env": p["key_env"],
            "models": [m.slug for m in MODELS if m.provider == pid],
        }
        for pid, p in PROVIDERS.items()
    ]
