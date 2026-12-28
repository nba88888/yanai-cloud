"""登录会话服务：创建、校验、刷新、撤销、设备数量限制、安全日志。"""

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session as OrmSession

from app.config import settings
from app.models import LoginThrottle, SecurityEvent, UserSession
from app.security import new_refresh_token, token_hash


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return request.client.host if request.client else None


def device_name_from(request: Request) -> str:
    """前端把中文设备名放在 X-Device-Name（percent-encoded，HTTP 头只能是 latin-1）。"""
    from urllib.parse import unquote

    raw = request.headers.get("x-device-name")
    if raw:
        try:
            name = unquote(raw).strip()
        except Exception:  # noqa: BLE001
            name = raw.strip()
        if name:
            return name[:120]
    ua = request.headers.get("user-agent", "")
    return (ua[:120] or "未知设备")


def platform_from(request: Request) -> str:
    raw = request.headers.get("x-device-platform", "")
    if raw:
        return raw.strip()[:64]
    ua = request.headers.get("user-agent", "").lower()
    if "android" in ua:
        return "Android"
    if "iphone" in ua or "ipad" in ua or "ios" in ua:
        return "iOS"
    if "windows" in ua:
        return "Windows"
    if "mac os" in ua or "macintosh" in ua:
        return "macOS"
    if "linux" in ua:
        return "Linux"
    return "Web"


def count_active(db: OrmSession, user_id: int) -> int:
    stmt = select(func.count(UserSession.id)).where(
        UserSession.user_id == user_id,
        UserSession.revoked_at.is_(None),
        UserSession.expires_at > utcnow(),
    )
    return int(db.scalar(stmt) or 0)


def create_session(db: OrmSession, user_id: int, request: Request) -> tuple[UserSession, str]:
    if count_active(db, user_id) >= settings.max_active_sessions:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"同时最多允许 {settings.max_active_sessions} 台设备登录，请先退出其他设备",
        )
    raw_refresh = new_refresh_token()
    row = UserSession(
        user_id=user_id,
        token_hash=token_hash(raw_refresh),
        device_name=device_name_from(request),
        platform=platform_from(request),
        user_agent=(request.headers.get("user-agent") or "")[:255] or None,
        ip_address=client_ip(request),
        expires_at=utcnow() + timedelta(days=settings.refresh_token_expire_days),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row, raw_refresh


def get_valid_session(db: OrmSession, session_id: int, user_id: int) -> UserSession | None:
    row = db.get(UserSession, session_id)
    if row is None or row.user_id != user_id:
        return None
    if row.revoked_at is not None or row.expires_at <= utcnow():
        return None
    return row


def touch(db: OrmSession, row: UserSession) -> None:
    """更新最后活动时间（每分钟最多写一次，避免每请求都写库）。"""
    now = utcnow()
    last = row.last_active_at
    if last is not None and last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    if last is None or (now - last).total_seconds() > 60:
        row.last_active_at = now
        db.commit()


def rotate_refresh(db: OrmSession, row: UserSession) -> str:
    raw = new_refresh_token()
    row.token_hash = token_hash(raw)
    row.last_active_at = utcnow()
    db.commit()
    return raw


def find_by_refresh(db: OrmSession, raw_refresh: str) -> UserSession | None:
    stmt = select(UserSession).where(UserSession.token_hash == token_hash(raw_refresh))
    row = db.scalars(stmt).first()
    if row is None or row.revoked_at is not None or row.expires_at <= utcnow():
        return None
    return row


def revoke(db: OrmSession, row: UserSession, reason: str) -> None:
    if row.revoked_at is None:
        row.revoked_at = utcnow()
        row.revoked_reason = reason[:64]


def revoke_others(db: OrmSession, user_id: int, keep_session_id: int | None, reason: str) -> int:
    stmt = select(UserSession).where(
        UserSession.user_id == user_id,
        UserSession.revoked_at.is_(None),
        UserSession.expires_at > utcnow(),
    )
    rows = list(db.scalars(stmt))
    revoked = 0
    for row in rows:
        if keep_session_id is not None and row.id == keep_session_id:
            continue
        revoke(db, row, reason)
        revoked += 1
    db.commit()
    return revoked


def list_sessions(db: OrmSession, user_id: int) -> list[UserSession]:
    stmt = (
        select(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None), UserSession.expires_at > utcnow())
        .order_by(UserSession.last_active_at.desc())
    )
    return list(db.scalars(stmt))


def log_event(
    db: OrmSession,
    event: str,
    request: Request | None = None,
    user_id: int | None = None,
    detail: str | None = None,
) -> None:
    db.add(
        SecurityEvent(
            user_id=user_id,
            event=event,
            detail=(detail or "")[:255] or None,
            ip_address=client_ip(request) if request else None,
            user_agent=((request.headers.get("user-agent") or "")[:255] or None) if request else None,
        )
    )
    db.commit()


def throttle_key(email: str, request: Request) -> str:
    return f"{email.lower().strip()}|{client_ip(request) or '-'}"[:320]


def check_locked(db: OrmSession, email: str, request: Request) -> None:
    row = db.get(LoginThrottle, throttle_key(email, request))
    if row and row.locked_until:
        locked = row.locked_until
        if locked.tzinfo is None:
            locked = locked.replace(tzinfo=timezone.utc)
        if locked > utcnow():
            remain = int((locked - utcnow()).total_seconds())
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                f"登录失败次数过多，请在 {max(remain, 1)} 秒后重试",
                {"Retry-After": str(max(remain, 1))},
            )


def record_failure(db: OrmSession, email: str, request: Request) -> None:
    key = throttle_key(email, request)
    row = db.get(LoginThrottle, key)
    if row is None:
        row = LoginThrottle(key=key, failures=1)
        db.add(row)
    else:
        row.failures += 1
    if row.failures >= settings.login_max_failures:
        row.locked_until = utcnow() + timedelta(minutes=settings.login_lock_minutes)
    db.commit()


def record_success(db: OrmSession, email: str, request: Request) -> None:
    row = db.get(LoginThrottle, throttle_key(email, request))
    if row is not None:
        db.delete(row)
        db.commit()
