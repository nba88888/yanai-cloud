"""长期记忆中心 API。所有查询强制 user_id 过滤，越权一律 404。"""

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import or_, select

from app.deps import CurrentUser, DbSession
from app.memory.extractor import CATEGORY_LABEL
from app.memory.service import audit, build_memory_context, get_settings, utcnow
from app.models import Memory, MemoryAudit, MemorySetting
from app.schemas import MemoryCreateIn, MemoryMergeIn, MemorySettingsIn, MemoryUpdateIn

router = APIRouter(prefix="/api/v1/memory", tags=["memory"])


def _out(row: Memory) -> dict:
    return {
        "id": row.id,
        "category": row.category,
        "category_label": CATEGORY_LABEL.get(row.category, row.category),
        "title": row.title,
        "content": row.content,
        "importance": row.importance,
        "status": row.status,
        "sensitive": row.sensitive,
        "sensitive_kind": row.sensitive_kind,
        "source_type": row.source_type,
        "source_conversation_id": row.source_conversation_id,
        "source_message_id": row.source_message_id,
        "source_excerpt": row.source_excerpt,
        "confidence": row.confidence,
        "merged_count": row.merged_count,
        "retrieval_count": row.retrieval_count,
        "last_retrieved_at": row.last_retrieved_at,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _settings_out(row: MemorySetting) -> dict:
    return {
        "auto_memory_enabled": row.auto_memory_enabled,
        "sensitive_auto_save": row.sensitive_auto_save,
        "max_inject_chars": row.max_inject_chars,
        "updated_at": row.updated_at,
    }


def _own(db: DbSession, user_id: int, memory_id: int) -> Memory:
    row = db.get(Memory, memory_id)
    if row is None or row.user_id != user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "记忆不存在")
    return row


@router.get("/settings")
def read_settings(db: DbSession, user: CurrentUser):
    row = get_settings(db, user.id)
    return {"settings": _settings_out(row), "categories": [{"key": k, "label": v} for k, v in CATEGORY_LABEL.items()]}


@router.patch("/settings")
def update_settings(payload: MemorySettingsIn, db: DbSession, user: CurrentUser):
    row = get_settings(db, user.id)
    if payload.auto_memory_enabled is not None:
        row.auto_memory_enabled = payload.auto_memory_enabled
    if payload.sensitive_auto_save is not None:
        row.sensitive_auto_save = payload.sensitive_auto_save
    if payload.max_inject_chars is not None:
        row.max_inject_chars = payload.max_inject_chars
    db.commit()
    db.refresh(row)
    audit(db, user.id, None, "settings_updated", f"auto={row.auto_memory_enabled} sensitive={row.sensitive_auto_save}")
    return _settings_out(row)


@router.get("/audit")
def list_audit(db: DbSession, user: CurrentUser, limit: int = Query(default=30, ge=1, le=200)):
    rows = db.scalars(
        select(MemoryAudit).where(MemoryAudit.user_id == user.id)
        .order_by(MemoryAudit.created_at.desc()).limit(limit)
    ).all()
    return [
        {"id": r.id, "memory_id": r.memory_id, "action": r.action, "detail": r.detail, "created_at": r.created_at}
        for r in rows
    ]


@router.get("/retrieve")
def preview_retrieve(q: str, db: DbSession, user: CurrentUser):
    """预览某句话会检索到哪些记忆（真实走检索逻辑，并写入命中计数）。"""
    text, used = build_memory_context(db, user.id, q)
    return {"query": q, "injected_chars": len(text), "memory_count": len(used), "used": used, "context": text}


@router.post("/merge")
def merge_memories(payload: MemoryMergeIn, db: DbSession, user: CurrentUser):
    target = _own(db, user.id, payload.target_id)
    if payload.target_id not in payload.ids:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "目标记忆必须在合并列表里")
    sources = [_own(db, user.id, mid) for mid in payload.ids if mid != payload.target_id]

    # 敏感信息必须先授权：否则把"待授权"的内容并进一条 active 记忆，
    # 等于绕过用户同意，让它直接进入检索与模型上下文
    waiting = [row for row in [target, *sources] if row.status == "pending_consent"]
    if waiting:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"记忆 {[row.id for row in waiting]} 属于敏感信息待授权状态，请先授权或拒绝后再合并",
        )

    for row in sources:
        # 跨类别合并也要保留原文，不能因为类别不同就静默丢掉用户记忆
        if row.content and row.content not in target.content:
            target.content = f"{target.content}\n{row.content}"
            target.merged_count += 1
        if row.sensitive:
            target.sensitive = True
            target.sensitive_kind = target.sensitive_kind or row.sensitive_kind
        target.importance = max(target.importance, row.importance)
        db.delete(row)
    if payload.title:
        target.title = payload.title
    if payload.content:
        target.content = payload.content
    target.source_type = "merged"
    target.updated_at = utcnow()
    db.commit()
    db.refresh(target)
    audit(db, user.id, target.id, "merged", f"deleted={[r.id for r in sources]}")
    return _out(target)


@router.get("")
def list_memories(
    db: DbSession,
    user: CurrentUser,
    category: str | None = Query(default=None),
    q: str | None = Query(default=None),
    status: str = Query(default="active", pattern="^(active|pending_consent|archived|all)$"),
    limit: int = Query(default=100, ge=1, le=300),
):
    stmt = select(Memory).where(Memory.user_id == user.id)
    if status != "all":
        stmt = stmt.where(Memory.status == status)
    if category:
        stmt = stmt.where(Memory.category == category)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Memory.title.ilike(like), Memory.content.ilike(like)))
    stmt = stmt.order_by(Memory.importance.desc(), Memory.updated_at.desc()).limit(limit)
    rows = list(db.scalars(stmt))
    counts = {}
    for row in db.scalars(select(Memory).where(Memory.user_id == user.id, Memory.status == "active")):
        counts[row.category] = counts.get(row.category, 0) + 1
    return {
        "memories": [_out(r) for r in rows],
        "total": len(rows),
        "counts_by_category": counts,
        "pending_consent": len(list(db.scalars(
            select(Memory.id).where(Memory.user_id == user.id, Memory.status == "pending_consent")
        ))),
    }


@router.post("", status_code=status.HTTP_201_CREATED)
def create_memory(payload: MemoryCreateIn, db: DbSession, user: CurrentUser):
    row = Memory(
        user_id=user.id,
        category=payload.category,
        title=payload.title,
        content=payload.content,
        importance=payload.importance,
        source_type="manual",
        confidence=1.0,
        status="active",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    audit(db, user.id, row.id, "manual_created", payload.category)
    return _out(row)


@router.get("/{memory_id}")
def get_memory(memory_id: int, db: DbSession, user: CurrentUser):
    row = _own(db, user.id, memory_id)
    return {**_out(row), "source": {
        "conversation_id": row.source_conversation_id,
        "message_id": row.source_message_id,
        "excerpt": row.source_excerpt,
    }}


@router.patch("/{memory_id}")
def update_memory(memory_id: int, payload: MemoryUpdateIn, db: DbSession, user: CurrentUser):
    row = _own(db, user.id, memory_id)
    if payload.category is not None:
        row.category = payload.category
    if payload.title is not None:
        row.title = payload.title
    if payload.content is not None:
        row.content = payload.content
    if payload.importance is not None:
        row.importance = payload.importance
    row.updated_at = utcnow()
    db.commit()
    db.refresh(row)
    audit(db, user.id, row.id, "updated", "用户手动修改")
    return _out(row)


@router.delete("/{memory_id}")
def delete_memory(memory_id: int, db: DbSession, user: CurrentUser):
    row = _own(db, user.id, memory_id)
    db.delete(row)
    db.commit()
    audit(db, user.id, memory_id, "deleted", "用户手动删除")
    return {"deleted": memory_id, "ok": True}


@router.post("/{memory_id}/approve")
def approve_memory(memory_id: int, db: DbSession, user: CurrentUser):
    """敏感记忆的明确授权：由 pending_consent 转 active，可被检索。"""
    row = _own(db, user.id, memory_id)
    if row.status != "pending_consent":
        return {"ok": True, "status": row.status, "message": "该记忆已不在待授权状态"}
    row.status = "active"
    row.updated_at = utcnow()
    db.commit()
    db.refresh(row)
    audit(db, user.id, row.id, "consent_granted", row.sensitive_kind or "sensitive")
    return {"ok": True, "status": row.status, "memory": _out(row)}


@router.post("/{memory_id}/reject")
def reject_memory(memory_id: int, db: DbSession, user: CurrentUser):
    row = _own(db, user.id, memory_id)
    db.delete(row)
    db.commit()
    audit(db, user.id, memory_id, "consent_rejected", "用户拒绝保存敏感信息")
    return {"deleted": memory_id, "ok": True}
