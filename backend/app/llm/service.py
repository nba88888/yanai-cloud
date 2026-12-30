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
    # 自动路由：只挑已配置 Key 的模型，绝不假装可用；同类候选里免费额度优先
    candidates = {
        "fast": ["groq/llama-3-3-70b", "google/gemini-2.0-flash", "openai/gpt-4o-mini"],
        "reasoning": ["anthropic/claude-3-5-haiku", "openai/gpt-4o", "deepseek/deepseek-chat"],
        "long": ["google/gemini-2.0-flash", "moonshot/moonshot-v1-8k", "openai/gpt-4o-mini"],
        "document": ["groq/llama-3-3-70b", "google/gemini-2.0-flash", "openai/gpt-4o-mini"],
    }.get(task or "fast") or ["groq/llama-3-3-70b", "google/gemini-2.0-flash", "openai/gpt-4o-mini"]
    for slug in candidates:
        spec = BY_SLUG[slug]
        if api_key_for(spec.provider):
            return RouteResult(spec)
    # 候选都不在：先找任何已配置的免费模型，最后才退到付费模型
    for spec in sorted(MODELS, key=lambda m: (not m.free_tier,)):
        if api_key_for(spec.provider):
            return RouteResult(spec)
    raise ModelNotConfigured("全部厂商", "OPENAI_API_KEY / GROQ_API_KEY 等")


def is_paid(spec: ModelSpec) -> bool:
    """没有官方免费额度的模型一律按付费处理（与 routers/models.py 的判定保持一致）。"""
    return not spec.free_tier


def backup_for(spec: ModelSpec, allow_paid: bool = False) -> ModelSpec | None:
    """同一任务找一个不同厂商、已配置 Key 的备用模型（不跨模型伪装）。

    allow_paid=False 时只挑免费额度的模型：用户没确认付费，就绝不偷偷切到要花钱的模型。
    """
    paid_candidate: ModelSpec | None = None
    for candidate in MODELS:
        if candidate.provider == spec.provider or not api_key_for(candidate.provider):
            continue
        if is_paid(candidate):
            if paid_candidate is None:
                paid_candidate = candidate
            continue
        return candidate
    return paid_candidate if allow_paid else None


class PaidFallbackBlocked(RuntimeError):
    """主模型失败、唯一可用的备用模型要收费，而用户没有确认付费。"""

    def __init__(self, spec: ModelSpec, backup: ModelSpec, reason: str):
        super().__init__(
            f"主模型 {spec.label} 调用失败（{reason}）；备用模型 {backup.label} 属于付费模型，"
            "未经你确认费用不会自动切换。换个免费模型或确认付费后重试。"
        )
        self.spec = spec
        self.backup = backup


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
    spec: ModelSpec, messages: list[dict], attempts: int = 2, allow_paid_backup: bool = False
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
    backup = backup_for(spec, allow_paid=allow_paid_backup)
    if backup is None:
        paid_only = backup_for(spec, allow_paid=True)
        if paid_only is not None and not allow_paid_backup:
            raise PaidFallbackBlocked(spec, paid_only, str(last_error) if last_error else "未知错误")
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
