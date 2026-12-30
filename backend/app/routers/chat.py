"""流式对话：SSE 逐块下发，结束后落库助手消息并记用量。"""

import json
import time

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.deps import CurrentUser, DbSession
from app.llm.client import ModelNotConfigured, api_key_for
from app.llm.registry import BY_SLUG
from app.llm.service import build_messages, pick_model, record_usage, stream_with_fallback
from app.models import Conversation, Message
from app.schemas import ChatStreamIn
from app.sessions import log_event

router = APIRouter(prefix="/api/v1/chat", tags=["chat"])

SYSTEM_PROMPT = "你是盐AI，一个中文优先的专业 AI 工作台助手。回答要准确、直接，不确定就说明不确定，不要编造。"


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.post("/stream")
async def chat_stream(
    payload: ChatStreamIn, request: Request, db: DbSession, user: CurrentUser,
):
    conv = db.execute(
        select(Conversation)
        .where(Conversation.id == payload.conversation_id, Conversation.user_id == user.id)
        .options(selectinload(Conversation.messages))
    ).scalar_one_or_none()
    if conv is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "对话不存在")

    # 先落用户消息，再调模型：即使模型失败，用户输入也不会丢
    user_msg = Message(conversation_id=conv.id, role="user", content=payload.content)
    db.add(user_msg)
    db.commit()
    db.refresh(user_msg)

    try:
        route = pick_model(payload.model_slug, payload.task)
    except KeyError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "未知的模型标识")
    except ModelNotConfigured as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))

    spec = route.spec
    # 未配置 Key 的模型必须在发起任何请求之前就拒绝，而不是边流边报错
    if api_key_for(spec.provider) is None:
        from app.llm.registry import PROVIDERS

        provider = PROVIDERS[spec.provider]
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{provider['label']} 未配置 API Key（服务端环境变量 {provider['key_env']}），该模型暂不可用",
        )
    history = [
        {"role": m.role if m.role != "system" else "user", "content": m.content}
        for m in conv.messages[-12:]
    ]
    history.append({"role": "user", "content": payload.content})
    messages = build_messages(SYSTEM_PROMPT, history)

    async def gen():
        started = time.monotonic()
        full: list[str] = []
        active_spec = spec
        fallback_from: str | None = None
        usage_prompt: int | None = None
        usage_completion: int | None = None
        usage_source = "missing"
        failure: str | None = None
        try:
            yield _sse({"type": "meta", "model": spec.slug, "label": spec.label,
                        "provider": spec.provider_label, "fallback_from": None})
            async for chunk, used_spec in stream_with_fallback(spec, messages):
                if chunk.failure and used_spec.slug != active_spec.slug:
                    # 主模型这次失败也要单独记账：否则用量表里只剩下备用模型的成功记录，
                    # 看不出真实发生过的失败调用（也无法评估切换频率）
                    record_usage(db, user.id, conv.id, active_spec, None, None, "missing",
                                 int((time.monotonic() - started) * 1000), "failed", chunk.failure)
                if used_spec.slug != active_spec.slug:
                    active_spec = used_spec
                    fallback_from = spec.slug
                    yield _sse({"type": "meta", "model": used_spec.slug, "label": used_spec.label,
                                "provider": used_spec.provider_label, "fallback_from": spec.slug,
                                "notice": f"{spec.label} 调用失败，已自动切换到 {used_spec.label}"})
                if chunk.delta:
                    full.append(chunk.delta)
                    yield _sse({"type": "delta", "text": chunk.delta})
                if chunk.done:
                    usage_prompt = chunk.usage.prompt_tokens
                    usage_completion = chunk.usage.completion_tokens
                    usage_source = chunk.usage.source
        except ModelNotConfigured as exc:
            failure = str(exc)
        except Exception as exc:  # noqa: BLE001
            failure = f"模型调用失败：{exc}"

        latency = int((time.monotonic() - started) * 1000)
        text = "".join(full)
        if failure and not text:
            record_usage(db, user.id, conv.id, active_spec, usage_prompt, usage_completion,
                         usage_source, latency, "failed", failure, fallback_from)
            yield _sse({"type": "error", "message": failure})
            yield _sse({"type": "done"})
            return

        if text:
            db.add(Message(conversation_id=conv.id, role="assistant", content=text, model_slug=active_spec.slug))
            conv.title = conv.title if conv.title and conv.title != "新对话" else payload.content[:40]
            db.commit()
        record_usage(db, user.id, conv.id, active_spec, usage_prompt, usage_completion,
                     usage_source, latency, "partial" if failure else "ok", failure, fallback_from)
        log_event(db, "model_call", request, user.id, f"{active_spec.slug} {latency}ms")
        yield _sse({
            "type": "usage",
            "prompt_tokens": usage_prompt,
            "completion_tokens": usage_completion,
            "source": usage_source,
            "latency_ms": latency,
        })
        if failure:
            yield _sse({"type": "warning", "message": failure})
        yield _sse({"type": "done", "model": active_spec.slug})

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
