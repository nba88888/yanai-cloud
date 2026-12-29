"""模型路由与用量记账。

Phase 8 第一阶段安全边界（2026-12-30 修订：受控免费重试/切换 + 状态码分级）：
- 只有 registry.FREE_ONLY_UPSTREAM 里的 OpenRouter :free 变体允许真正发请求；
  最底层 client.stream_chat 自己也会在发 HTTP 前拒绝非白名单模型。
- 生产策略（stream_model_controlled）：一条用户消息最多 3 次上游 POST，同一模型最多 2 次；
  429 不重试原模型、可切下一条免费模型；402/401/403/400 fail-fast（不重试、不切换）；
  5xx 与"连接未建立"有限重试；读/写超时与响应中断按结果未知处理（不重试、不切换）；
  已输出部分内容后立即停止，绝不用另一个模型从头重生成；任何路径都切不到付费模型。
- 服务端**没有**任何运行时关闭白名单的开关——想调用付费模型必须改代码。
- 一次性真实验收脚本（tools/free-model-live-check.py）是另一套策略：每个模型一次 POST、失败即停。
"""

from dataclasses import dataclass, field
from typing import AsyncIterator

from sqlalchemy.orm import Session as OrmSession

from app.llm.client import (
    ModelNotConfigured, StreamChunk, UpstreamError, UpstreamOutcomeUnknown,
    api_key_for, stream_chat,
)
# FreeOnlyViolation 定义在 registry（让最底层 client 也能用）；这里导入即再导出，
# 历史导入路径 from app.llm.service import FreeOnlyViolation 保持可用。
from app.llm.registry import (
    BY_SLUG, FREE_FIRST, MODELS, PROVIDERS, FreeOnlyViolation, ModelSpec, is_free_only,
)
from app.models import ModelUsage
from app.sessions import utcnow



@dataclass
class RouteResult:
    spec: ModelSpec
    fallback_from: str | None = None


def _ensure_free_only(spec: ModelSpec) -> None:
    """统一硬闸（无条件）：解析出的真实 provider + upstream ID 必须过白名单。"""
    if not is_free_only(spec):
        raise FreeOnlyViolation(spec.slug, spec.provider, spec.upstream_model)


def pick_model(requested: str | None, task: str | None = None) -> RouteResult:
    """手动指定优先；auto 时只按"免费优先"顺序挑一个白名单内的 :free 模型。"""
    if requested and requested not in ("auto", ""):
        spec = BY_SLUG.get(requested)
        if spec is None:
            raise KeyError(requested)
        # 显式指定也要过白名单：付费模型、非 :free 模型、跨厂商模型一律拒绝
        _ensure_free_only(spec)
        return RouteResult(spec)
    # 自动路由：只走白名单内的 :free 变体（无条件）
    for slug in FREE_FIRST:
        spec = BY_SLUG[slug]
        if not is_free_only(spec):
            continue
        if api_key_for(spec.provider):
            return RouteResult(spec)
    raise ModelNotConfigured(
        "免费模型（OpenRouter :free）",
        "OPENROUTER_API_KEY（在服务端 .env 配置即可，免费申请、无需绑卡）",
    )


def build_messages(system_prompt: str | None, history: list[dict]) -> list[dict]:
    msgs = []
    if system_prompt:
        msgs.append({"role": "system", "content": system_prompt})
    msgs.extend(history)
    return msgs


class PartialStreamError(RuntimeError):
    """已经开始向用户输出内容后上游中断：绝不再重试/切换，避免重复或混合回复。"""

    kind = "partial"
    outcome = "failed"

    def __init__(self, message: str, emitted_chars: int):
        super().__init__(message)
        self.emitted_chars = emitted_chars


# 生产调用策略常量（与一次性验收脚本的"每模型一次"策略相互独立）
MAX_POSTS_PER_MESSAGE = 3      # 一条用户消息最多 3 次上游 POST
MAX_ATTEMPTS_PER_MODEL = 2     # 同一模型最多尝试 2 次
DEFAULT_REQUEST_TIMEOUT = 90.0  # 单次请求读超时上限
MAX_CALL_SECONDS = 150.0        # 整条调用链的总时间预算（防止单条 SSE 最坏等待过长）
MIN_REQUEST_WINDOW_SECONDS = 2.0  # 预算剩余不足这个值就不再发新请求


class ModelCallBudgetExceeded(RuntimeError):
    """整条模型调用超出总时间预算：不再发起任何新的上游 POST。"""

    kind = "budget_exceeded"
    outcome = "failed"

    def __init__(self, seconds: float, posts: int):
        self.seconds = seconds
        self.posts = posts
        super().__init__(
            f"整条模型调用超出总时间预算（{seconds:.0f} 秒，已发 {posts} 次请求），已停止，不再发起新请求。"
        )


@dataclass
class PostRecord:
    """一次真实上游 POST 的追踪记录（每次 POST 一条，供审计落库）。

    只记录模型标识、状态码/异常类型、结果、用量与"是否已向用户输出"；
    不含 API Key、Bearer、Authorization 或任何请求头。
    """

    seq: int
    slug: str
    upstream: str
    attempt: int
    outcome: str                    # ok / failed / outcome_unknown
    status: int | None = None
    error: str | None = None
    switched: bool = False          # 本次之后是否切换到别的模型
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    usage_source: str = "missing"
    emitted_chars: int = 0          # 本次 POST 已向用户输出的字符数

    def usage_text(self) -> str:
        if self.prompt_tokens is None and self.completion_tokens is None:
            return "-"
        p = "-" if self.prompt_tokens is None else self.prompt_tokens
        c = "-" if self.completion_tokens is None else self.completion_tokens
        return f"{p}/{c}"

    def audit_detail(self) -> str:
        """落 SecurityEvent.detail 的一行（<=255 字符，且不含任何敏感头）。"""
        return (
            f"seq={self.seq}/{MAX_POSTS_PER_MESSAGE} model={self.slug} upstream={self.upstream} "
            f"attempt={self.attempt} status={self.status if self.status is not None else '-'} "
            f"outcome={self.outcome} switched={'yes' if self.switched else 'no'} "
            f"usage={self.usage_text()}/{self.usage_source} emitted={self.emitted_chars} "
            f"error={(self.error or '-')[:48]}"
        )[:255]


@dataclass
class CallTrace:
    """一次用户消息的调用轨迹：记账、审计与"是否发生过切换"的唯一依据。

    字段语义（严格区分，不混用）：
    - posts：本次消息已发出的上游 POST 总次数；
    - attempts_by_model[slug]：该模型第几次尝试（序号，不是总数）；
    - records：每次 POST 一条 PostRecord；
    - switched_from：最初请求的模型 slug，仅在真的切换过时非空。
    """

    spec: ModelSpec | None = None
    posts: int = 0
    attempts_by_model: dict[str, int] = field(default_factory=dict)
    failures: list[str] = field(default_factory=list)
    switched_from: str | None = None
    records: list[PostRecord] = field(default_factory=list)

    @property
    def used_slug(self) -> str:
        return self.spec.slug if self.spec is not None else ""

    def note_failure(self, slug: str, attempt: int, reason: str) -> None:
        self.failures.append(f"{slug}#{attempt} {reason}"[:160])

    def record_post(
        self,
        *,
        slug: str,
        upstream: str,
        attempt: int,
        outcome: str,
        status: int | None = None,
        error: str | None = None,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        usage_source: str = "missing",
        emitted_chars: int = 0,
    ) -> PostRecord:
        rec = PostRecord(
            seq=len(self.records) + 1, slug=slug, upstream=upstream, attempt=attempt,
            outcome=outcome, status=status, error=error, prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens, usage_source=usage_source,
            emitted_chars=emitted_chars,
        )
        self.records.append(rec)
        return rec

    def mark_last_switched(self) -> None:
        if self.records:
            self.records[-1].switched = True

    def summary(self) -> str:
        """审计用的一行摘要：每个模型试了几次、失败原因（截断，不含敏感内容）。"""
        if not self.failures:
            return f"posts={self.posts}"
        return f"posts={self.posts} " + "; ".join(self.failures)[:200]


def audit_posts(db: OrmSession, request, user_id: int, trace: CallTrace) -> int:
    """把 trace 里每次真实上游 POST 写成一条 SecurityEvent（event=model_post）。

    每次 POST 都能事后追踪：序号、模型、HTTP 状态/异常类型、结果、是否切换、
    可获得的原始 usage、是否已向用户输出。不含 Key/请求头。
    """
    from app.sessions import log_event

    for rec in trace.records:
        log_event(db, "model_post", request, user_id, rec.audit_detail())
    return len(trace.records)


def failure_info(exc: Exception) -> dict:
    """把异常翻译成统一的 {kind,status,message}，chat 与 knowledge 用同一套口径。"""
    if isinstance(exc, PartialStreamError):
        return {"kind": "partial", "status": None, "message": str(exc)}
    if isinstance(exc, ModelCallBudgetExceeded):
        return {"kind": exc.kind, "status": None, "message": str(exc)}
    if isinstance(exc, UpstreamError):
        return {"kind": exc.kind, "status": exc.status, "message": exc.user_message}
    if isinstance(exc, FreeOnlyViolation):
        return {"kind": "free_only_violation", "status": None, "message": str(exc)}
    if isinstance(exc, ModelNotConfigured):
        return {"kind": "model_not_configured", "status": None, "message": str(exc)}
    return {"kind": "unknown", "status": None,
            "message": f"模型调用失败（{type(exc).__name__}）：{str(exc)[:160]}"}


def free_chain_for(spec: ModelSpec) -> list[ModelSpec]:
    """受控免费备用链：只含白名单内的 :free 模型，指定模型排第一，其余按 FREE_FIRST 顺序。

    链上每个候选都必须通过 is_free_only（provider=openrouter、zero_cost、上游精确命中、
    以 :free 结尾），因此**不可能**出现付费模型或跨厂商模型。
    """
    _ensure_free_only(spec)
    chain = [spec]
    for slug in FREE_FIRST:
        cand = BY_SLUG[slug]
        if cand.slug == spec.slug or not is_free_only(cand):
            continue
        if api_key_for(cand.provider):
            chain.append(cand)
    return chain


async def stream_model_controlled(
    spec: ModelSpec,
    messages: list[dict],
    trace: CallTrace | None = None,
    *,
    budget_seconds: float | None = None,
) -> AsyncIterator[StreamChunk]:
    """受控免费调用（生产策略）：最多 3 次 POST，同一模型最多 2 次尝试，整链有时间预算。

    分类处理（与 client 的异常类型一一对应）：
    - 429 RateLimitError：不重试原模型，允许切下一条免费白名单模型；
    - 402 PaymentRequiredError：账户级问题，fail-fast（不重试、不切换、绝不切付费）；
    - 401/403 UpstreamAuthError、400/其他 4xx UpstreamRequestError：fail-fast；
    - 5xx UpstreamServerError：同模型有限重试一次，仍失败可切下一条免费模型；
    - ConnectError/ConnectTimeout（UpstreamConnectError）：确认请求未发出，允许同模型有限重试；
    - ReadTimeout/WriteTimeout/响应中断（UpstreamOutcomeUnknown）：结果未知，不重试、不切换；
    - 其他未分类异常：一律按结果未知处理，不重试、不切换；
    - 已向用户输出过任何内容后发生任何异常：立即 PartialStreamError，绝不用另一个模型重生成；
    - 总 POST 达到 MAX_POSTS_PER_MESSAGE 或超出 MAX_CALL_SECONDS：立即停止。
    每次 POST 都会写入 trace.records，供审计逐条落库。
    """
    import time

    _ensure_free_only(spec)
    trace = trace if trace is not None else CallTrace()
    chain = free_chain_for(spec)
    emitted = 0
    last_error: Exception | None = None
    first_slug = spec.slug
    budget = MAX_CALL_SECONDS if budget_seconds is None else float(budget_seconds)
    deadline = time.monotonic() + budget
    budget_hit = False

    for idx, cand in enumerate(chain):
        if trace.posts >= MAX_POSTS_PER_MESSAGE:
            break
        has_next = idx + 1 < len(chain)
        attempt = 0
        while attempt < MAX_ATTEMPTS_PER_MODEL and trace.posts < MAX_POSTS_PER_MESSAGE:
            remaining = deadline - time.monotonic()
            if remaining < MIN_REQUEST_WINDOW_SECONDS:
                budget_hit = True
                trace.note_failure(cand.slug, attempt, "budget_exhausted")
                break
            attempt += 1
            trace.posts += 1
            trace.attempts_by_model[cand.slug] = attempt
            trace.spec = cand
            if cand.slug != first_slug and trace.switched_from is None:
                trace.switched_from = first_slug
            attempt_emitted = 0
            saw_done = False
            try:
                async for chunk in stream_chat(
                    cand, messages, timeout=min(DEFAULT_REQUEST_TIMEOUT, max(remaining, MIN_REQUEST_WINDOW_SECONDS))
                ):
                    if chunk.delta:
                        emitted += len(chunk.delta)
                        attempt_emitted += len(chunk.delta)
                    if chunk.done:
                        saw_done = True
                        trace.record_post(
                            slug=cand.slug, upstream=cand.upstream_model, attempt=attempt,
                            outcome="ok", status=200,
                            prompt_tokens=chunk.usage.prompt_tokens,
                            completion_tokens=chunk.usage.completion_tokens,
                            usage_source=chunk.usage.source, emitted_chars=attempt_emitted,
                        )
                    yield chunk
                if not saw_done:
                    # 200 但没有结束标记：响应中断，结果未知，不得自动重试
                    raise UpstreamOutcomeUnknown(None, "流在 [DONE]/message_stop 之前结束")
                return
            except (ModelNotConfigured, FreeOnlyViolation):
                raise
            except UpstreamError as exc:
                trace.record_post(
                    slug=cand.slug, upstream=cand.upstream_model, attempt=attempt,
                    outcome=exc.outcome,
                    status=exc.status,
                    error=f"{exc.kind}:{exc.status}" if exc.status is not None else exc.kind,
                    emitted_chars=attempt_emitted,
                )
                trace.note_failure(cand.slug, attempt, f"{exc.kind}:{exc.status}" if exc.status is not None else exc.kind)
                if emitted > 0:
                    raise PartialStreamError(exc.user_message, emitted) from exc
                if exc.outcome == "outcome_unknown":
                    raise
                if exc.kind in ("payment_required", "upstream_auth", "upstream_request"):
                    # 账户级/权限/请求非法：fail-fast，不重试、不切换
                    raise
                last_error = exc
                if exc.retryable and attempt < MAX_ATTEMPTS_PER_MODEL and trace.posts < MAX_POSTS_PER_MESSAGE:
                    continue
                if has_next and trace.posts < MAX_POSTS_PER_MESSAGE:
                    trace.mark_last_switched()
                break
            except Exception as exc:  # noqa: BLE001
                # 无法确认请求是否已被上游处理：按结果未知处理，不重试、不切换
                trace.record_post(
                    slug=cand.slug, upstream=cand.upstream_model, attempt=attempt,
                    outcome="outcome_unknown", error=type(exc).__name__,
                    emitted_chars=attempt_emitted,
                )
                trace.note_failure(cand.slug, attempt, type(exc).__name__)
                wrapped = UpstreamOutcomeUnknown(exc, "未分类异常")
                if emitted > 0:
                    raise PartialStreamError(wrapped.user_message, emitted) from exc
                raise wrapped from exc

    if last_error is not None:
        raise last_error
    if budget_hit:
        raise ModelCallBudgetExceeded(budget, trace.posts)
    raise UpstreamOutcomeUnknown(None, "未产生任何可用响应")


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
