from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.deps import CurrentUser, DbSession
from app.memory.extractor import extract_candidates
from app.memory.service import save_from_message
from app.models import Conversation, Message
from app.schemas import (
    ConversationCreate,
    ConversationDetail,
    ConversationOut,
    MessageCreate,
    MessageOut,
    MessageWriteResult,
)

router = APIRouter(prefix="/api/v1/conversations", tags=["conversations"])

NO_MODEL_NOTICE = "消息已保存到云端。当前服务端没有配置任何厂商 API Key，所以不会产生 AI 回复；配置 Key 后可真实流式回复。"


def _owned_conversation(db, conversation_id: int, user_id: int) -> Conversation:
    """按 (id, user_id) 查询，越权访问统一返回 404，不泄露他人对话是否存在。"""
    conv = db.execute(
        select(Conversation).where(Conversation.id == conversation_id, Conversation.user_id == user_id)
    ).scalar_one_or_none()
    if conv is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "对话不存在")
    return conv


@router.get("", response_model=list[ConversationOut])
def list_conversations(user: CurrentUser, db: DbSession):
    rows = db.execute(
        select(Conversation)
        .where(Conversation.user_id == user.id)
        .order_by(Conversation.updated_at.desc())
    ).scalars().all()
    return [ConversationOut.model_validate(row) for row in rows]


@router.post("", response_model=ConversationOut, status_code=status.HTTP_201_CREATED)
def create_conversation(body: ConversationCreate, user: CurrentUser, db: DbSession):
    conv = Conversation(user_id=user.id, title=(body.title or "新对话").strip()[:200] or "新对话")
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return ConversationOut.model_validate(conv)


@router.get("/{conversation_id}", response_model=ConversationDetail)
def get_conversation(conversation_id: int, user: CurrentUser, db: DbSession):
    conv = db.execute(
        select(Conversation)
        .where(Conversation.id == conversation_id, Conversation.user_id == user.id)
        .options(selectinload(Conversation.messages))
    ).scalar_one_or_none()
    if conv is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "对话不存在")
    data = ConversationOut.model_validate(conv)
    return ConversationDetail(
        **data.model_dump(),
        messages=[MessageOut.model_validate(m) for m in sorted(conv.messages, key=lambda m: m.id)],
    )


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(conversation_id: int, user: CurrentUser, db: DbSession):
    conv = _owned_conversation(db, conversation_id, user.id)
    db.delete(conv)
    db.commit()
    return None


@router.post("/{conversation_id}/messages", response_model=MessageWriteResult, status_code=status.HTTP_201_CREATED)
def create_message(conversation_id: int, body: MessageCreate, user: CurrentUser, db: DbSession):
    conv = _owned_conversation(db, conversation_id, user.id)
    msg = Message(conversation_id=conv.id, role="user", content=body.content, model_slug=body.model_slug)
    db.add(msg)
    conv.updated_at = datetime.now(timezone.utc)
    if conv.title == "新对话":
        conv.title = body.content.strip().replace("\n", " ")[:40] or "新对话"
    db.commit()
    db.refresh(msg)
    db.refresh(conv)

    candidates = extract_candidates(body.content)
    saved = save_from_message(db, user.id, conv.id, msg.id, body.content, candidates)
    notice = NO_MODEL_NOTICE
    if saved:
        notice += f" 同时从这条消息里识别出 {len(saved)} 条长期记忆候选。"

    return MessageWriteResult(
        message=MessageOut.model_validate(msg),
        conversation_updated_at=conv.updated_at,
        notice=notice,
        memories=saved,
    )
