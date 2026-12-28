from datetime import datetime, timezone
from urllib.parse import unquote

from fastapi import APIRouter, Header, HTTPException, status
from sqlalchemy import select

from app.config import settings
from app.deps import CurrentUser, DbSession
from app.models import User, UserDevice
from app.schemas import TokenOut, UserLogin, UserOut, UserRegister
from app.security import create_access_token, hash_password, verify_password

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.post("/register", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
def register(body: UserRegister, db: DbSession, x_device_name: str | None = Header(default=None)):
    if len(body.password) < settings.password_min_length:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"密码至少 {settings.password_min_length} 位")
    email = body.email.lower()
    if db.execute(select(User).where(User.email == email)).scalar_one_or_none() is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "该邮箱已注册")
    user = User(
        email=email,
        password_hash=hash_password(body.password),
        display_name=body.display_name or email.split("@")[0][:64],
    )
    db.add(user)
    db.flush()
    _touch_device(db, user.id, x_device_name)
    db.commit()
    db.refresh(user)
    return TokenOut(
        access_token=create_access_token(user.id),
        expires_in=settings.access_token_expire_minutes * 60,
        user=UserOut.model_validate(user),
    )


@router.post("/login", response_model=TokenOut)
def login(body: UserLogin, db: DbSession, x_device_name: str | None = Header(default=None)):
    email = body.email.lower()
    user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if user is None or not verify_password(body.password, user.password_hash):
        # 不区分"用户不存在"和"密码错误"，避免账号枚举
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "邮箱或密码不正确")
    _touch_device(db, user.id, x_device_name)
    db.commit()
    return TokenOut(
        access_token=create_access_token(user.id),
        expires_in=settings.access_token_expire_minutes * 60,
        user=UserOut.model_validate(user),
    )


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser):
    return UserOut.model_validate(user)


def _touch_device(db, user_id: int, device_name: str | None) -> None:
    """记录/更新设备，供后续设备管理阶段使用；未提供设备名时跳过。"""
    # HTTP 头只能是 latin-1，中文设备名需 URL 编码后传；这里统一解码
    name = unquote((device_name or "").strip())[:120]
    if not name:
        return
    device = db.execute(
        select(UserDevice).where(UserDevice.user_id == user_id, UserDevice.device_name == name)
    ).scalar_one_or_none()
    now = datetime.now(timezone.utc)
    if device is None:
        db.add(UserDevice(user_id=user_id, device_name=name, last_active_at=now))
    else:
        device.last_active_at = now
