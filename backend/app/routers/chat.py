"""流式对话：检索长期记忆与本人知识库注入 → SSE 流式产出 → 落库 → 抽取新记忆 → 记用量。"""

import json
import time

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.deps import CurrentUser, DbSession
from app.knowledge.service import build_knowledge_context
from app.llm.client import ModelNotConfigured
from app.llm.pricing import estimate_cost
from app.llm.registry import PROVIDERS
from app.llm.service import PartialStreamError, build_messages, pick_model, record_usage, stream_with_fallback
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
    except ModelNotConfigured as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))

    spec = route.spec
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

    # 知识库只检索**本人**的文件；命中内容一律包在不可信数据块里注入，绝不执行文档里的指令
    knowledge_text, knowledge_used = build_knowledge_context(db, user.id, payload.content)
    system_prompt = BASE_PROMPT
    if memory_text:
        system_prompt += "\n\n" + memory_text
    if knowledge_text:
        system_prompt += "\n\n" + knowledge_text

    history = [
        {"role": m.role if m.role != "system" else "user", "content": m.content}
        for m in conv.messages[-12:]
        if m.id != user_msg.id
    ]
    history.append({"role": "user", "content": payload.content})
    messages = build_messages(system_prompt, history)

    async def _produce():
        started = time.monotonic()
        parts: list[str] = []
        active_spec = spec
        fallback_from: str | None = None
        usage_prompt: int | None = None
        usage_completion: int | None = None
        usage_source = "missing"
        failure: str | None = None
        partial = False

        yield _sse({
            "type": "meta", "model": spec.slug, "label": spec.label,
            "provider": spec.provider_label, "fallback_from": None,
            "paid": paid, "estimate_usd": estimate["usd"] if paid else 0,
            "memory_used": memory_used,
            "memory_injected_chars": len(memory_text),
            "knowledge_used": knowledge_used,
            "knowledge_injected_chars": len(knowledge_text),
        })
        try:
            async for chunk, used_spec in stream_with_fallback(
                spec, messages,
                allow_paid_backup=payload.confirm_paid,  # 未确认付费时绝不自动切到付费备用模型
            ):
                if used_spec.slug != active_spec.slug:
                    active_spec = used_spec
                    fallback_from = spec.slug
                    yield _sse({"type": "meta", "model": used_spec.slug, "label": used_spec.label,
                                "provider": used_spec.provider_label, "fallback_from": spec.slug,
                                "notice": f"{spec.label} 调用失败，已自动切换到 {used_spec.label}"})
                if chunk.delta:
                    parts.append(chunk.delta)
                    yield _sse({"type": "delta", "text": chunk.delta})
                if chunk.done:
                    usage_prompt = chunk.usage.prompt_tokens
                    usage_completion = chunk.usage.completion_tokens
                    usage_source = chunk.usage.source
        except PartialStreamError as exc:
            # 已经输出过内容：不再重试、不再切换，避免重复/混合回复
            partial = True
            failure = f"上游在输出过程中中断（已保留已生成内容，未重试）：{exc}"
        except ModelNotConfigured as exc:
            failure = str(exc)
        except Exception as exc:  # noqa: BLE001
            failure = f"模型调用失败：{exc}"

        latency = int((time.monotonic() - started) * 1000)
        text = "".join(parts)

        if failure and not text:
            record_usage(db, user.id, conv.id, active_spec, usage_prompt, usage_completion,
                         usage_source, latency, "failed", failure, fallback_from)
            yield _sse({"type": "error", "message": failure})
            yield _sse({"type": "done"})
            return

        if text:
            db.add(Message(conversation_id=conv.id, role="assistant", content=text, model_slug=active_spec.slug))
            if conv.title in (None, "", "新对话"):
                conv.title = payload.content[:40]
            db.commit()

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
            "knowledge_count": len(knowledge_used),
            "memory_saved": saved,
        })
        if failure:
            yield _sse({"type": "warning", "message": failure})
        yield _sse({"type": "done", "model": active_spec.slug, "partial": partial})

    async def gen():
        # 流式响应期间用的是请求作用域的 Session：生成器结束时显式回滚收尾，
        # 保证不会留下"idle in transaction"的连接把后续请求（如建表/清理）锁死。
        try:
            async for item in _produce():
                yield item
        finally:
            db.rollback()

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
