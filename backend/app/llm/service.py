"""模型路由、重试、备用模型与用量记账。"""

import time
from dataclasses import dataclass
from typing import AsyncIterator

from sqlalchemy.orm import Session as OrmSession

from app.llm.client import (
    ModelNotConfigured,
    StreamChunk,
    UpstreamError,
    api_key_for,
    provider_ready,
    stream_chat,
)
from app.llm.registry import (
    BY_SLUG,
    FREE_ROUTE_PRIORITY,
    MODELS,
    PROVIDERS,
    ModelSpec,
    free_models,
    requires_key,
)
from app.models import ModelUsage
from app.sessions import utcnow


@dataclass
class RouteResult:
    spec: ModelSpec
    fallback_from: str | None = None


NO_FREE_CHANNEL_MSG = (
    "当前没有任何可用的免费模型通道：OpenRouter / Groq / Gemini 都未配置 Key，"
    "免密钥通道也被关闭。系统不会为省事去调付费模型。"
    "请在本机环境变量里配置 OPENROUTER_API_KEY 或 GROQ_API_KEY（申请方式见 docs/FREE-MODEL-CATALOG.md）。"
)


def pick_model(requested: str | None, task: str | None = None) -> RouteResult:
    """手动指定优先；auto 时只从免费条目里挑，绝不退到付费模型。"""
    if requested and requested not in ("auto", ""):
        spec = BY_SLUG.get(requested)
        if spec is None:
            raise KeyError(requested)
        return RouteResult(spec)

    for spec in free_models():
        if provider_ready(spec.provider):
            return RouteResult(spec)
    raise ModelNotConfigured("全部免费通道", "OPENROUTER_API_KEY / GROQ_API_KEY")


def backup_for(spec: ModelSpec) -> ModelSpec | None:
    """备用模型只允许是免费模型：免费模型失败时绝不自动落到付费模型（避免产生费用）。"""
    for candidate in free_models():
        if candidate.slug == spec.slug:
            continue
        if provider_ready(candidate.provider):
            return candidate
    return None


def failover_notice(primary: ModelSpec, backup: ModelSpec) -> str:
    """切换模型时给用户看的一句话，说明不会产生费用。"""
    return f"{primary.label} 调用失败，已自动切换到免费模型 {backup.label}（未产生任何费用）"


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
        except Exception as exc:  # noqa: BLE001
            if emitted > 0:
                raise PartialStreamError(str(exc), emitted) from exc
            if isinstance(exc, UpstreamError) and not exc.retryable:
                # 额度/限流：不再重试同一模型（重试只会继续烧免费额度）
                last_error = exc
                break
            last_error = exc
            if attempt + 1 < attempts:
                continue
    backup = backup_for(spec)
    if backup is None:
        raise last_error if last_error else RuntimeError("模型调用失败")
    # 备用只可能是免费模型（backup_for 已保证），不会产生任何费用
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
            "configured": provider_ready(spec.provider),
            "requires_key": requires_key(spec.provider),
            "free_tier": spec.free_tier,
            "rate_limit_note": spec.note,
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
