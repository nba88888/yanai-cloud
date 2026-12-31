"""第十五阶段：匿名身份跨设备迁移接口。

新设备（未登录）发起 → 旧设备（已登录）批准 → 新设备认领并拿到自己的登录会话。
全程不需要邮箱密码，也不需要手机号。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth_cookies import set_auth_cookies
from app.config import settings
from app.db import get_db
from app.deps import get_current_user
from app.device_transfer import (
    approve_transfer,
    cancel_transfer,
    claim_transfer,
    preview_transfer,
    request_transfer,
)
from app.models import User
from app.schemas import AuthResult, UserOut
from app.security import create_access_token, new_csrf_token

router = APIRouter(prefix="/api/v1/auth/device-transfer", tags=["device-transfer"])


class RequestIn(BaseModel):
    device_name: str = Field(default="新设备", max_length=64)
    platform: str = Field(default="unknown", max_length=16)


class ClaimIn(BaseModel):
    claim_token: str = Field(min_length=8, max_length=200)


@router.post("/request", status_code=201)
def create_request(payload: RequestIn, request: Request, db: Session = Depends(get_db)) -> dict:
    return request_transfer(db, request, payload.device_name, payload.platform)


@router.get("/{code}")
def preview(
    code: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    # 预览也要求登录：未登录的人不能拿接口去枚举口令
    return preview_transfer(db, request, code)


@router.post("/{code}/approve")
def approve(
    code: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return approve_transfer(db, request, code, user)


@router.post("/{code}/cancel")
def cancel(
    code: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return cancel_transfer(db, request, code, user)


@router.post("/{code}/claim", response_model=AuthResult)
def claim(
    code: str,
    payload: ClaimIn,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> AuthResult:
    user, session, raw_refresh = claim_transfer(db, request, code, payload.claim_token)
    access = create_access_token(user.id, session.id)
    csrf = new_csrf_token()
    set_auth_cookies(response, access, raw_refresh, csrf)
    native = bool(request.headers.get("x-device-platform") or request.headers.get("x-native-client"))
    return AuthResult(
        user=UserOut.model_validate(user),
        csrf_token=csrf,
        expires_in=settings.access_token_expire_minutes * 60,
        session_id=session.id,
        access_token=access,
        refresh_token=raw_refresh if native else None,
    )
