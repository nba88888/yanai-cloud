"""模型路由、重试、备用模型与用量记账。"""

import time
from dataclasses import dataclass
from typing import AsyncIterator

from sqlalchemy.orm import Session as OrmSession

from app.llm.client import ModelNotConfigured, UpstreamError, StreamChunk, api_key_for, stream_chat
from app.llm.registry import BY_SLUG, MODELS, PROVIDERS, ModelSpec
from app.models import ModelUsage
from app.sessions import utcnow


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


def backup_for(spec: ModelSpec, allow=None) -> ModelSpec | None:
    """找一个不同厂商、已配置 Key 的备用模型（不跨模型伪装）。

    allow 是调用方的准入判断（例如“付费模型必须用户已确认”）。
    备用切换绝不能绕过付费授权：否则免费模型失败时会偷偷调用付费模型。
    """
    for candidate in MODELS:
        if candidate.provider == spec.provider:
            continue
        if not api_key_for(candidate.provider):
            continue
        if allow is not None and not allow(candidate):
            continue
        return candidate
    return None


def build_messages(system_prompt: str | None, history: list[dict]) -> list[dict]:
    msgs = []
    if system_prompt:
        msgs.append({"role": "system", "content": system_prompt})
    msgs.extend(history)
    return msgs


class PartialStreamError(RuntimeError):
    """已经开始向用户输出内容后上游中断：绝不再重试/切换，避免重复或混合回复。"""

    def __init__(self, message: str, emitted_chars: int):
        super().__init__(message)
        self.emitted_chars = emitted_chars


async def stream_with_fallback(
    spec: ModelSpec, messages: list[dict], attempts: int = 2, backup_allow=None
) -> AsyncIterator[tuple[StreamChunk, ModelSpec]]:
    """主模型失败时：还没输出过内容就重试/切换备用；已输出过内容则直接抛 PartialStreamError。"""
    last_error: Exception | None = None
    emitted = 0
    for attempt in range(attempts):
        try:
            async for chunk in stream_chat(spec, messages):
                if chunk.delta:
                    emitted += len(chunk.delta)
                yield chunk, spec
            return
        except ModelNotConfigured:
            raise
        except Exception as exc:  # noqa: BLE001
            if emitted > 0:
                raise PartialStreamError(str(exc), emitted) from exc
            last_error = exc
            if attempt + 1 < attempts:
                continue
    backup = backup_for(spec, backup_allow)
    if backup is None:
        raise last_error if last_error else RuntimeError("模型调用失败")
    yield StreamChunk(delta=""), backup  # 占位，调用方据 spec 变化识别已切换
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
    # refresh 会开启一个新事务：这里再提交一次，避免把“未提交事务”留给连接池，
    # 否则别的连接做 TRUNCATE / 迁移等需要排他锁的操作会被无限期阻塞
    db.commit()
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
