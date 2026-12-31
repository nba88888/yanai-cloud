"""创始人（唯一超级管理员）接口：一次性初始化、管理员授予/撤销、内部运营概览。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_current_user
from app.founder import (
    ROLE_ADMIN,
    ROLE_FOUNDER,
    founder_overview,
    get_founder,
    grant_admin,
    init_founder,
    is_founder,
    revoke_admin,
)
from app.models import User

router = APIRouter(prefix="/api/v1/founder", tags=["founder"])


class InitPayload(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    token: str = Field(min_length=1, max_length=200)


class AdminPayload(BaseModel):
    email: str = Field(min_length=3, max_length=255)


@router.get("/status")
def founder_status(db: Session = Depends(get_db)) -> dict:
    """给客户端判断"是否需要展示创始人初始化入口"，不泄露任何凭证。"""
    founder = get_founder(db)
    return {
        "initialized": founder is not None,
        "founder_email": founder.email if founder else None,
    }


@router.post("/init")
def founder_init(payload: InitPayload, request: Request, db: Session = Depends(get_db)) -> dict:
    user = init_founder(db, request, payload.email, payload.token)
    return {
        "ok": True,
        "user_id": user.id,
        "email": user.email,
        "role": user.role,
        "message": "创始人初始化完成。之后用邮箱验证码登录即可，无需记忆密码。",
    }


@router.get("/overview")
def overview(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    if not is_founder(user):
        from fastapi import HTTPException

        raise HTTPException(403, "只有创始人可以查看运营概览")
    return founder_overview(db)


@router.get("/admins")
def list_admins(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    if not is_founder(user):
        from fastapi import HTTPException

        raise HTTPException(403, "只有创始人可以查看管理员列表")
    rows = db.scalars(select(User).where(User.role.in_([ROLE_ADMIN, ROLE_FOUNDER])).order_by(User.id)).all()
    return {
        "items": [
            {"user_id": r.id, "email": r.email, "role": r.role, "display_name": r.display_name} for r in rows
        ]
    }


@router.post("/admins")
def add_admin(
    payload: AdminPayload,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    target = grant_admin(db, request, user, payload.email)
    return {"ok": True, "user_id": target.id, "email": target.email, "role": target.role}


@router.delete("/admins/{user_id}")
def remove_admin(
    user_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    target = revoke_admin(db, request, user, user_id)
    return {"ok": True, "user_id": target.id, "role": target.role}
