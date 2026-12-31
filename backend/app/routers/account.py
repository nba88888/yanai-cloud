"""账号数据权益：导出与注销（对应"数据备份、恢复、导出和删除"原则）。

导出只包含当前用户自己的数据；注销需要显式确认口令，删除后无法恢复，
并且只删这一个账号，不影响任何其他账号与线上业务。
"""

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import delete, select

from app.deps import CurrentUser, DbSession
from app.models import Conversation, KnowledgeFile, Memory, Message, User
from app.quota import usage_snapshot

router = APIRouter(prefix="/api/v1/account", tags=["account"])

DELETE_CONFIRM = "注销我的账号"


@router.get("/export")
def export_my_data(db: DbSession, user: CurrentUser):
    """把当前账号的数据导成一份 JSON（不含密码哈希与令牌）。"""
    conversations = db.scalars(select(Conversation).where(Conversation.user_id == user.id)).all()
    items = []
    for conv in conversations:
        messages = db.scalars(
            select(Message).where(Message.conversation_id == conv.id).order_by(Message.id)
        ).all()
        items.append(
            {
                "id": conv.id,
                "title": conv.title,
                "created_at": conv.created_at.isoformat(),
                "updated_at": conv.updated_at.isoformat(),
                "messages": [
                    {
                        "id": m.id,
                        "role": m.role,
                        "content": m.content,
                        "model_slug": m.model_slug,
                        "created_at": m.created_at.isoformat(),
                    }
                    for m in messages
                ],
            }
        )
    memories = db.scalars(select(Memory).where(Memory.user_id == user.id)).all()
    files = db.scalars(select(KnowledgeFile).where(KnowledgeFile.user_id == user.id)).all()
    return {
        "user": {
            "id": user.id,
            "email": user.email,
            "display_name": user.display_name,
            "is_guest": user.is_guest,
            "created_at": user.created_at.isoformat(),
        },
        "conversations": items,
        "memories": [
            {"id": m.id, "category": m.category, "content": m.content, "created_at": m.created_at.isoformat()}
            for m in memories
        ],
        "files": [
            {"id": f.id, "filename": f.filename, "size_bytes": f.size_bytes, "ext": f.ext}
            for f in files
        ],
        "usage": usage_snapshot(db, user.id),
        "note": "这份导出不含密码、令牌与任何其他用户的数据。",
    }


@router.delete("")
def delete_my_account(payload: dict, db: DbSession, user: CurrentUser):
    """注销账号：必须显式输入确认口令，删的就是这一个账号。"""
    if (payload or {}).get("confirm") != DELETE_CONFIRM:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"请确认后再操作：需要在 confirm 字段里填写「{DELETE_CONFIRM}」",
        )
    user_id = user.id
    # 先删会话与业务数据，再删账号；全部限定 user_id，不触碰其他用户
    for model in (Message,):
        db.execute(
            delete(model).where(
                model.conversation_id.in_(select(Conversation.id).where(Conversation.user_id == user_id))
            )
        )
    db.execute(delete(Conversation).where(Conversation.user_id == user_id))
    db.execute(delete(Memory).where(Memory.user_id == user_id))
    db.execute(delete(KnowledgeFile).where(KnowledgeFile.user_id == user_id))
    db.execute(delete(User).where(User.id == user_id))
    db.commit()
    return {"ok": True, "message": "账号与数据已删除，无法恢复。"}
