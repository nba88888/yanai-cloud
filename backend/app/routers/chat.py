"""流式对话：检索长期记忆注入 → SSE 流式产出 → 落库 → 抽取新记忆 → 记用量。"""

import json
import time

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.deps import CurrentUser, DbSession
from app.llm.client import ModelNotConfigured, UpstreamError
from app.llm.pricing import estimate_cost
from app.llm.registry import BY_SLUG, FREE_ONLY_SLUGS, PROVIDERS, is_free_only
from app.llm.service import (
    CallTrace, FreeOnlyViolation, ModelCallBudgetExceeded, PartialStreamError, audit_posts,
    build_messages, failure_info, pick_model, record_usage, stream_model_controlled,
)
from app.memory.extractor import CATEGORY_LABEL, extract_candidates
from app.memory.service import get_settings, save_from_message
from app.models import Conversation, Message
from app.routers.models import _paid as is_paid
from app.schemas import ChatStreamIn
from app.sessions import log_event

router = APIRouter(prefix="/api/v1/chat", tags=["chat"])

BASE_PROMPT = "你是盐AI，一个中文优先的专业 AI 工作台助手。回答要准确、直接，不确定就说明不确定，不要编造。"


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.post("/stream")
async def chat_stream(payload: ChatStreamIn, request: Request, db: DbSession, user: CurrentUser):
    conv = db.execute(
        select(Conversation)
        .where(Conversation.id == payload.conversation_id, Conversation.user_id == user.id)
        .options(selectinload(Conversation.messages))
    ).scalar_one_or_none()
    if conv is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "对话不存在")

    try:
        route = pick_model(payload.model_slug, payload.task)
    except KeyError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "未知的模型标识")
    except FreeOnlyViolation as exc:
        # 本阶段硬闸：白名单以外的模型一律拒绝，confirm_paid 也不能绕过
        log_event(db, "free_only_blocked", request, user.id, f"{exc.slug} <- {exc.upstream}")
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail={
                "type": "free_only_violation",
                "message": str(exc),
                "model": exc.slug,
                "upstream": exc.upstream,
                "allowed": list(FREE_ONLY_SLUGS),
                "note": "本阶段只允许 OpenRouter :free 零价变体；不接受 confirm_paid 绕过。",
            },
        )
    except ModelNotConfigured as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))

    spec = route.spec
    # 第二道硬闸：对最终解析出的 provider + upstream 再核一次白名单
    if not is_free_only(spec):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail={"type": "free_only_violation", "model": spec.slug,
                    "upstream": spec.upstream_model, "allowed": list(FREE_ONLY_SLUGS)},
        )
    if not __import__("os").environ.get(PROVIDERS[spec.provider]["key_env"], "").strip():
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{PROVIDERS[spec.provider]['label']} 未配置 API Key（服务端环境变量 "
            f"{PROVIDERS[spec.provider]['key_env']}），该模型暂不可用",
        )

    # 付费模型：先给预估，必须用户明确确认才发请求
    paid = is_paid(spec)
    estimate = estimate_cost(spec, len(payload.content) + 400)
    if paid:
        not_confirmed = not payload.confirm_paid
        over_budget = (
            payload.confirm_paid
            and estimate["available"]
            and payload.max_cost_usd is not None
            and estimate["usd"] is not None
            and payload.max_cost_usd < estimate["usd"]
        )
        if not_confirmed or over_budget:
            raise HTTPException(
                status.HTTP_402_PAYMENT_REQUIRED,
                detail={
                    "type": "payment_required",
                    "message": (
                        "该模型为付费模型：确认费用后才能调用。"
                        if estimate["available"]
                        else "该模型为付费模型，且未配置价目表，无法预估金额。确认后再调用。"
                    ),
                    "model": spec.slug,
                    "label": spec.label,
                    "estimate": estimate,
                    "requires": "confirm_paid=true" + ("，且 max_cost_usd 不低于预估" if estimate["available"] else ""),
                },
            )

    # 只把用户这条消息先落库；记忆注入在模型调用前完成
    user_msg = Message(conversation_id=conv.id, role="user", content=payload.content)
    db.add(user_msg)
    db.commit()
    db.refresh(user_msg)

    settings = get_settings(db, user.id)
    from app.memory.service import build_memory_context

    memory_text, memory_used = build_memory_context(db, user.id, payload.content)
    system_prompt = BASE_PROMPT + ("\n\n" + memory_text if memory_text else "")

    history = [
        {"role": m.role if m.role != "system" else "user", "content": m.content}
        for m in conv.messages[-12:]
        if m.id != user_msg.id
    ]
    history.append({"role": "user", "content": payload.content})
    messages = build_messages(system_prompt, history)

    async def gen():
        started = time.monotonic()
        parts: list[str] = []
        usage_prompt: int | None = None
        usage_completion: int | None = None
        usage_source = "missing"

        yield _sse({
            "type": "meta", "model": spec.slug, "label": spec.label,
            "provider": spec.provider_label, "fallback_from": None,
            "paid": paid, "estimate_usd": estimate["usd"] if paid else 0,
            "zero_cost": spec.zero_cost,
            "free_limits": spec.free_limits,
            "memory_used": memory_used,
            "memory_injected_chars": len(memory_text),
        })
        # 生产策略：受控免费重试/切换（≤3 次 POST、同一模型 ≤2 次、绝不切付费模型）。
        # 每次请求的模型、尝试序号、状态码、结果都记在 trace 里，事后逐条落审计。
        trace = CallTrace()
        announced = spec.slug
        fail: dict | None = None
        try:
            async for chunk in stream_model_controlled(spec, messages, trace):
                if trace.used_slug and trace.used_slug != announced:
                    announced = trace.used_slug
                    used = BY_SLUG[announced]
                    yield _sse({
                        "type": "meta", "model": used.slug, "label": used.label,
                        "provider": used.provider_label, "fallback_from": spec.slug,
                        "posts": trace.posts, "switched": True,
                        "notice": f"{spec.label} 调用失败，已受控切换到同为免费的 {used.label}",
                    })
                if chunk.delta:
                    parts.append(chunk.delta)
                    yield _sse({"type": "delta", "text": chunk.delta})
                if chunk.done:
                    usage_prompt = chunk.usage.prompt_tokens
                    usage_completion = chunk.usage.completion_tokens
                    usage_source = chunk.usage.source
        except (PartialStreamError, UpstreamError, ModelCallBudgetExceeded) as exc:
            fail = failure_info(exc)
        except FreeOnlyViolation as exc:
            fail = failure_info(exc)
            log_event(db, "free_only_blocked", request, user.id, f"{exc.slug} <- {exc.upstream}")
        except ModelNotConfigured as exc:
            fail = failure_info(exc)
        except Exception as exc:  # noqa: BLE001 - 兜底：不重试、不切换，如实报错
            fail = failure_info(exc)

        latency = int((time.monotonic() - started) * 1000)
        text = "".join(parts)
        used_spec = trace.spec or spec
        switched_from = trace.switched_from if used_spec.slug != spec.slug else None
        # 空回答：没有任何有效文本、也没有异常 → 不得当成功，不保存空助手消息，也不重试
        empty = False
        if not text and fail is None:
            empty = True
            fail = {
                "kind": "empty_response", "status": None,
                "message": "模型返回了空回答（没有任何有效文本），本次未保存助手消息，也不会自动重试。",
            }

        # 每次真实上游 POST 一条追踪记录：序号/模型/状态码/结果/是否切换/usage/是否已输出
        audit_posts(db, request, user.id, trace)

        # 只要发生过重试/切换就留一条摘要审计（逐条明细见 model_post）
        if trace.failures:
            log_event(db, "model_call_retry", request, user.id,
                      f"{spec.slug} -> {used_spec.slug} {trace.summary()[:200]}")

        if fail and not text:
            status_str = "empty_response" if empty else "failed"
            record_usage(db, user.id, conv.id, used_spec, usage_prompt, usage_completion,
                         usage_source, latency, status_str, fail["message"], switched_from)
            if empty:
                log_event(db, "model_call_empty", request, user.id,
                          f"{used_spec.slug} posts={trace.posts} 空回答：未保存助手消息")
            else:
                if fail["kind"] == "rate_limited":
                    # 额度/限流：单独事件，便于和账户级 402、普通 5xx 区分
                    log_event(db, "model_quota_exhausted", request, user.id,
                              f"{used_spec.slug} posts={trace.posts} {fail['message'][:120]}")
                elif fail["kind"] == "payment_required":
                    # 账户级余额/支付问题：单独事件
                    log_event(db, "model_payment_required", request, user.id,
                              f"{used_spec.slug} posts={trace.posts} {fail['message'][:120]}")
                # 失败审计：只记模型标识、错误类型与截断后的错误，不记 Key、请求头或消息正文
                log_event(db, "model_call_failed", request, user.id,
                          f"{used_spec.slug} {fail['kind']} {fail['message'][:100]}")
            yield _sse({"type": "error", "message": fail["message"],
                        "error_type": fail["kind"], "status": fail["status"]})
            yield _sse({"type": "done", "model": used_spec.slug, "partial": False,
                        "posts": trace.posts, "switched": bool(switched_from)})
            return

        if text:
            db.add(Message(conversation_id=conv.id, role="assistant", content=text, model_slug=used_spec.slug))
            if conv.title in (None, "", "新对话"):
                conv.title = payload.content[:40]
            db.commit()

        record_usage(db, user.id, conv.id, used_spec, usage_prompt, usage_completion,
                     usage_source, latency, "partial" if fail else "ok",
                     fail["message"] if fail else None, switched_from)
        if fail:
            # 已输出部分内容后失败：独立审计事件，与"完全失败"区分
            log_event(db, "model_call_partial", request, user.id,
                      f"{used_spec.slug} {fail['kind']} posts={trace.posts} "
                      f"emitted={len(text)} {fail['message'][:80]}")
        log_event(db, "model_call", request, user.id,
                  f"{used_spec.slug} {latency}ms posts={trace.posts} "
                  f"switched={'yes' if switched_from else 'no'}")

        # 抽取长期记忆（关闭自动记忆则不抽）
        saved: list[dict] = []
        if text and settings.auto_memory_enabled:
            candidates = extract_candidates(text[:2000])
            saved = save_from_message(db, user.id, conv.id, user_msg.id, text, candidates)
            saved = [s for s in saved if s["action"] in ("created", "merged", "pending_consent")]

        yield _sse({
            "type": "usage",
            "prompt_tokens": usage_prompt,
            "completion_tokens": usage_completion,
            "source": usage_source,
            "latency_ms": latency,
            "memory_count": len(memory_used),
            "memory_saved": saved,
        })
        if fail:
            yield _sse({"type": "warning", "message": fail["message"],
                        "error_type": fail["kind"], "status": fail["status"]})
        yield _sse({"type": "done", "model": used_spec.slug, "partial": bool(fail and text),
                    "posts": trace.posts, "switched": bool(switched_from)})

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
