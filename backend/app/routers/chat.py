"""流式对话：记忆注入 + 证据检索 → SSE 流式产出 → 断言核验 → 证据/断言落库 → 抽取记忆 → 记用量。"""

import asyncio
import json
import time

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.deps import CurrentUser, DbSession
from app.llm.client import ModelNotConfigured, UpstreamError, provider_ready
from app.llm.pricing import estimate_cost
from app.llm.registry import PROVIDERS
from app.llm.service import (
    PartialStreamError,
    build_messages,
    failover_notice,
    pick_model,
    record_usage,
    stream_with_fallback,
)
from app.memory.extractor import CATEGORY_LABEL, extract_candidates
from app.memory.service import get_settings, save_from_message
from app.models import AnswerClaim, Conversation, Evidence, Message
from app.routers.models import _paid as is_paid
from app.schemas import ChatStreamIn
from app.sessions import log_event
from app.truthfulness import pipeline
from app.truthfulness.store import add_claims, add_evidence, load_message_truth

router = APIRouter(prefix="/api/v1/chat", tags=["chat"])

BASE_PROMPT = "你是盐AI，一个中文优先的专业 AI 工作台助手。回答要准确、直接，不确定就说明不确定，不要编造。"


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.post("/stream")
async def chat_stream(payload: ChatStreamIn, request: Request, db: DbSession, user: CurrentUser):
    # 免费额度闸门：超限直接友好拒绝，绝不自动转付费模型或产生费用
    from app.quota import chat_budget_problem

    budget_issue = chat_budget_problem(db, user.id)
    if budget_issue:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, budget_issue)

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
    except ModelNotConfigured as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))

    spec = route.spec
    if not provider_ready(spec.provider):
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
    # 证据检索：在独立线程 + 独立 Session 里做，超时/异常都收敛成降级状态
    truth = await asyncio.to_thread(pipeline.gather_evidence, user.id, payload.content)
    system_prompt = BASE_PROMPT + ("\n\n" + memory_text if memory_text else "")
    if truth.prompt_block:
        system_prompt += "\n\n" + truth.prompt_block

    history = [
        {"role": m.role if m.role != "system" else "user", "content": m.content}
        for m in conv.messages[-12:]
        if m.id != user_msg.id
    ]
    history.append({"role": "user", "content": payload.content})
    messages = build_messages(system_prompt, history)

    def _persist_answer(text: str, *, verdict: str | None, outcome=None) -> int | None:
        """落库助手消息 + 本次注入的证据 + 逐句断言；返回 message_id。"""
        if not text:
            return None
        row = Message(
            conversation_id=conv.id,
            role="assistant",
            content=text,
            model_slug=spec.slug,
            truth_verdict=verdict,
        )
        db.add(row)
        if conv.title in (None, "", "新对话"):
            conv.title = payload.content[:40]
        db.commit()
        db.refresh(row)
        for item in truth.items:
            add_evidence(
                db,
                message_id=row.id,
                marker=item.marker,
                quote=item.quote,
                file_id=item.file_id,
                chunk_idx=item.chunk_idx,
                locator=item.locator,
                score=item.score,
            )
        if outcome is not None:
            add_claims(db, message_id=row.id, claims=outcome.claims)
        db.commit()
        return row.id

    async def gen():
        started = time.monotonic()
        parts: list[str] = []
        active_spec = spec
        fallback_from: str | None = None
        usage_prompt: int | None = None
        usage_completion: int | None = None
        usage_source = "missing"
        failure: str | None = None
        partial = False
        cancelled = False

        yield _sse({
            "type": "meta", "model": spec.slug, "label": spec.label,
            "provider": spec.provider_label, "fallback_from": None,
            "paid": paid, "estimate_usd": estimate["usd"] if paid else 0,
            "memory_used": memory_used,
            "memory_injected_chars": len(memory_text),
            "retrieval_status": truth.status,
            "retrieval_elapsed_ms": truth.elapsed_ms,
            "evidence_injected_chars": len(truth.prompt_block),
        })
        # 先给证据，再出答案：前端可以立刻展示"这次引用了哪些资料"
        yield _sse(pipeline.evidence_event(truth))
        try:
            async for chunk, used_spec in stream_with_fallback(spec, messages):
                if used_spec.slug != active_spec.slug:
                    active_spec = used_spec
                    fallback_from = spec.slug
                    yield _sse({"type": "meta", "model": used_spec.slug, "label": used_spec.label,
                                "provider": used_spec.provider_label, "fallback_from": spec.slug,
                                "notice": failover_notice(spec, used_spec)})
                if chunk.delta:
                    parts.append(chunk.delta)
                    yield _sse({"type": "delta", "text": chunk.delta})
                if chunk.done:
                    usage_prompt = chunk.usage.prompt_tokens
                    usage_completion = chunk.usage.completion_tokens
                    usage_source = chunk.usage.source
        except (asyncio.CancelledError, GeneratorExit):
            # 客户端断开：保留已生成内容并照常落库，但不再向已关闭的流里写东西
            cancelled = True
        except PartialStreamError as exc:
            # 已经输出过内容：不再重试、不再切换，避免重复/混合回复
            partial = True
            failure = f"上游在输出过程中中断（已保留已生成内容，未重试）：{exc}"
        except ModelNotConfigured as exc:
            failure = str(exc)
        except UpstreamError as exc:
            # 402/429 是免费额度与限流的真实反馈：原样讲清楚，且明确"没有产生付费调用"
            failure = exc.friendly()
        except Exception as exc:  # noqa: BLE001
            failure = f"模型调用失败：{exc}"

        latency = int((time.monotonic() - started) * 1000)
        text = "".join(parts)

        if cancelled:
            _persist_answer(text, verdict="unverified" if text else None)
            record_usage(db, user.id, conv.id, active_spec, usage_prompt, usage_completion,
                         usage_source, latency, "cancelled", "客户端取消（已保留已生成内容）", fallback_from)
            return

        if failure and not text:
            record_usage(db, user.id, conv.id, active_spec, usage_prompt, usage_completion,
                         usage_source, latency, "failed", failure, fallback_from)
            yield _sse({"type": "error", "message": failure})
            yield _sse({"type": "done"})
            return

        message_id: int | None = None
        verdict: str | None = None
        if text:
            # 断言核验 → 写真实性等级 → 证据/断言落库（都在同一事务里完成）
            outcome = pipeline.verify(truth, text)
            verdict = pipeline.decide_verdict(truth, outcome)
            message_id = _persist_answer(text, verdict=verdict, outcome=outcome)
            yield _sse(pipeline.truth_event(verdict, outcome, message_id=message_id))
        elif truth.note:
            yield _sse({"type": "warning", "message": truth.note})

        record_usage(db, user.id, conv.id, active_spec, usage_prompt, usage_completion,
                     usage_source, latency, "partial" if (failure or partial) else "ok",
                     failure, fallback_from)
        log_event(db, "model_call", request, user.id, f"{active_spec.slug} {latency}ms")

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
        if failure:
            yield _sse({"type": "warning", "message": failure})
        yield _sse({"type": "done", "model": active_spec.slug, "partial": partial,
                    "message_id": message_id, "truth_verdict": verdict})

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/messages/{message_id}/truth")
def message_truth(message_id: int, db: DbSession, user: CurrentUser):
    """历史消息的证据与断言查询（只读；非本人一律 404，不泄露存在性）。"""
    data = load_message_truth(db, user_id=user.id, message_id=message_id)
    if data is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "消息不存在")
    data["verdict"] = data["truth_verdict"]
    data["verdict_label"] = pipeline.VERDICT_LABELS.get(data["truth_verdict"] or "", "未记录真实性判定")
    data["disclosure"] = {
        "literal_match_meaning": "引文与原文一致（未判断语义是否支持该断言）",
        "registered_meaning": "用户登记，未核验",
    }
    return data


@router.get("/conversations/{conversation_id}/truth")
def conversation_truth(conversation_id: int, db: DbSession, user: CurrentUser, limit: int = 30):
    """整段对话的真实性摘要，供历史记录恢复时渲染等级与引用（按 user 隔离）。"""
    conv = db.execute(
        select(Conversation).where(Conversation.id == conversation_id, Conversation.user_id == user.id)
    ).scalar_one_or_none()
    if conv is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "对话不存在")

    rows = db.execute(
        select(Message)
        .where(Message.conversation_id == conv.id, Message.role == "assistant")
        .order_by(Message.id.desc())
        .limit(max(1, min(limit, 100)))
    ).scalars().all()

    items = []
    for row in reversed(rows):
        detail = load_message_truth(db, user_id=user.id, message_id=row.id)
        if detail is None:
            continue
        items.append({
            "message_id": row.id,
            "truth_verdict": detail["truth_verdict"],
            "verdict_label": pipeline.VERDICT_LABELS.get(detail["truth_verdict"] or "", "未记录真实性判定"),
            "evidence": [
                {
                    "marker": ev["marker"],
                    "title": (ev.get("file") or {}).get("filename") or "（来源已删除）",
                    "source_label": (ev.get("file") or {}).get("source_label"),
                    "source": ev.get("source"),
                    "quote": ev["quote"],
                }
                for ev in detail["evidence"]
            ],
            "claims": detail["claims"],
        })
    return {"conversation_id": conv.id, "items": items}
