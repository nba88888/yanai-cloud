"""模型路由、重试、备用模型与用量记账。"""

import time
from dataclasses import dataclass
from typing import AsyncIterator

from sqlalchemy.orm import Session as OrmSession

from app.llm.client import FreeQuotaError, ModelNotConfigured, UpstreamError, StreamChunk, api_key_for, stream_chat
from app.llm.registry import BY_SLUG, FREE_FIRST, MODELS, PROVIDERS, ModelSpec, is_free_class
from app.models import ModelUsage
from app.sessions import utcnow


@dataclass
class RouteResult:
    spec: ModelSpec
    fallback_from: str | None = None


def pick_model(requested: str | None, task: str | None = None) -> RouteResult:
    """手动指定优先；auto 时只按"免费优先"顺序挑一个已配置的免费模型，绝不自动选付费模型。"""
    if requested and requested not in ("auto", ""):
        spec = BY_SLUG.get(requested)
        if spec is None:
            raise KeyError(requested)
        return RouteResult(spec)
    # 自动路由：只走免费清单（零价变体或官方免费额度），按顺序取第一个已配置 Key 的
    for slug in FREE_FIRST:
        spec = BY_SLUG[slug]
        if api_key_for(spec.provider):
            return RouteResult(spec)
    raise ModelNotConfigured(
        "免费模型（OpenRouter / Groq）",
        "OPENROUTER_API_KEY 或 GROQ_API_KEY（在服务端 .env 配置其一即可，免费申请、无需绑卡）",
    )


def backup_for(spec: ModelSpec) -> ModelSpec | None:
    """备用模型只能同级：免费模型失败时绝不会切到收费模型；换厂商但保持免费。"""
    if not is_free_class(spec):
        # 付费模型之间也不自动替用户换，避免产生未确认的费用
        return None
    for slug in FREE_FIRST:
        candidate = BY_SLUG[slug]
        if candidate.provider != spec.provider and api_key_for(candidate.provider):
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
    spec: ModelSpec, messages: list[dict], attempts: int = 2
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
        except FreeQuotaError as exc:
            # 额度/限流类错误：不在同一模型上重试（重试只会继续消耗当日次数）
            if emitted > 0:
                raise PartialStreamError(exc.message, emitted) from exc
            last_error = exc
            break
        except Exception as exc:  # noqa: BLE001
            if emitted > 0:
                raise PartialStreamError(str(exc), emitted) from exc
            last_error = exc
            if attempt + 1 < attempts:
                continue
    backup = backup_for(spec)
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
            "zero_cost": spec.zero_cost,
            "free_limits": spec.free_limits,
            "note": spec.note,
            "docs": provider["docs"],
            "free_docs": provider.get("free_docs"),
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
            "free_limits": p.get("free_limits"),
            "free_docs": p.get("free_docs"),
            "models": [m.slug for m in MODELS if m.provider == pid],
        }
        for pid, p in PROVIDERS.items()
    ]
