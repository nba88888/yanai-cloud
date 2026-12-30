"""来源登记与证据读取接口（设计稿 §12）。

口径（§4.6，不得改写文案）：
    - source_status 只能是 registered（用户登记，未核验）；
    - trust_level 只是用户自评排序优先级，不是权威认证；
    - 公共来源对所有登录用户只读，任何用户不可写。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.deps import CurrentUser, DbSession
from app.models import Source
from app.schemas import SourceIn, SourcePatchIn
from app.truthfulness import store
from app.truthfulness.policy import SOURCE_STATUS_LABELS, UNREGISTERED_DOC_LABEL
from app.truthfulness.sources import (
    PUBLIC_OWNER_KEY,
    SourceForbiddenError,
    SourcePayload,
    SourceValidationError,
    create_source,
    is_stale,
    owner_key_for,
    soft_delete,
    update_source,
    visible_owner_keys,
)

router = APIRouter(prefix="/api/v1", tags=["truthfulness"])


def _serialize(row: Source) -> dict:
    return {
        "id": row.id,
        "kind": row.kind,
        "title": row.title,
        "publisher": row.publisher,
        "url": row.url,
        "file_id": row.file_id,
        "visibility": row.visibility,
        "published_at": row.published_at,
        "valid_days": row.valid_days,
        "valid_until": row.valid_until,
        "expires_at": row.expires_at,
        "stale": is_stale(row),
        "date_unknown": row.date_unknown,
        "trust_level": row.trust_level,
        # 文案固定，禁止前端渲染成"已认证/官方认证/可信来源"
        "trust_level_meaning": "用户自评优先级，不是权威认证",
        "source_status": row.source_status,
        "source_status_label": SOURCE_STATUS_LABELS.get(row.source_status, SOURCE_STATUS_LABELS["registered"]),
        "status": row.status,
        "note": row.note,
        "owned": row.owner_key != PUBLIC_OWNER_KEY,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


@router.get("/sources")
def list_sources(user: CurrentUser, db: DbSession, include_public: bool = True):
    """本人 + 公共来源只读列表；公共来源在 T1 只是预留字段，当前无数据。"""
    keys = visible_owner_keys(user.id) if include_public else [owner_key_for(user.id)]
    rows = db.execute(
        select(Source).where(Source.owner_key.in_(keys)).order_by(Source.id.desc())
    ).scalars().all()
    return {
        "items": [_serialize(row) for row in rows],
        "disclosure": {
            "source_status_note": "registered = 用户登记，未核验；系统当前不做任何来源真实性核验",
            "unregistered_doc_label": UNREGISTERED_DOC_LABEL,
        },
    }


@router.post("/sources", status_code=status.HTTP_201_CREATED)
def create_source_endpoint(payload: SourceIn, user: CurrentUser, db: DbSession):
    try:
        row = create_source(
            db,
            user.id,
            SourcePayload(
                kind=payload.kind,
                title=payload.title,
                publisher=payload.publisher,
                url=payload.url,
                file_id=payload.file_id,
                published_at=payload.published_at,
                fetched_at=payload.fetched_at,
                content_sha256=payload.content_sha256,
                trust_level=payload.trust_level,
                valid_days=payload.valid_days,
                valid_until=payload.valid_until,
                note=payload.note,
                source_status=payload.source_status,
            ),
        )
    except SourceValidationError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    except SourceForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    return _serialize(row)


@router.patch("/sources/{source_id}")
def patch_source_endpoint(source_id: int, payload: SourcePatchIn, user: CurrentUser, db: DbSession):
    changes = payload.model_dump(exclude_unset=True)
    try:
        row = update_source(db, user.id, source_id, changes)
    except SourceValidationError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    except SourceForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    return _serialize(row)


@router.delete("/sources/{source_id}")
def delete_source_endpoint(source_id: int, user: CurrentUser, db: DbSession):
    try:
        row = soft_delete(db, user.id, source_id)
    except SourceForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    return {"id": row.id, "status": row.status}


@router.get("/evidence/messages/{message_id}")
def get_message_evidence(message_id: int, user: CurrentUser, db: DbSession):
    """仅本人可见；他人消息与不存在统一 404（不泄露存在性）。"""
    payload = store.load_message_truth(db, user_id=user.id, message_id=message_id, )
    if payload is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "消息不存在")
    payload["verdict"] = payload["truth_verdict"]
    payload["disclosure"] = {
        "literal_match_meaning": "引文与原文一致（未判断语义是否支持该断言）",
        "registered_meaning": SOURCE_STATUS_LABELS["registered"],
    }
    return payload
