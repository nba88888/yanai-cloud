from fastapi import APIRouter, HTTPException, Request, Response, status

from app.auth_cookies import clear_auth_cookies
from app.deps import CurrentSession, CurrentUser, DbSession
from app.models import UserSession
from app.schemas import RevokeResult, SessionOut
from app.sessions import list_sessions, log_event, revoke, revoke_others, utcnow

router = APIRouter(prefix="/api/v1/sessions", tags=["sessions"])


def _to_out(row: UserSession, current_id: int) -> SessionOut:
    return SessionOut(
        id=row.id,
        device_name=row.device_name,
        platform=row.platform,
        ip_address=row.ip_address,
        created_at=row.created_at,
        last_active_at=row.last_active_at,
        expires_at=row.expires_at,
        current=row.id == current_id,
    )


@router.get("", response_model=list[SessionOut])
def my_sessions(db: DbSession, user: CurrentUser, session: CurrentSession):
    return [_to_out(row, session.id) for row in list_sessions(db, user.id)]


@router.delete("/{session_id}", response_model=RevokeResult)
def revoke_one(session_id: int, request: Request, response: Response, db: DbSession,
               user: CurrentUser, session: CurrentSession):
    row = db.get(UserSession, session_id)
    # 越权（别人的会话）一律按 404 处理，不泄露存在性
    if row is None or row.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "会话不存在")
    if row.revoked_at is not None:
        return RevokeResult(revoked=0, message="该会话已退出")
    is_self = row.id == session.id
    revoke(db, row, "remote_logout")
    db.commit()
    log_event(db, "session_revoked", request, user.id, f"session={row.id} self={is_self}")
    if is_self:
        clear_auth_cookies(response)
        return RevokeResult(revoked=1, message="当前设备已退出")
    return RevokeResult(revoked=1, message="该设备已被远程退出")


@router.post("/revoke-others", response_model=RevokeResult)
def revoke_other_sessions(request: Request, db: DbSession, user: CurrentUser, session: CurrentSession):
    count = revoke_others(db, user.id, session.id, "revoke_others")
    log_event(db, "sessions_revoked_others", request, user.id, f"count={count}")
    return RevokeResult(revoked=count, message=f"已退出其他 {count} 台设备")


@router.post("/revoke-all", response_model=RevokeResult)
def revoke_everything(request: Request, response: Response, db: DbSession,
                      user: CurrentUser, session: CurrentSession):
    count = revoke_others(db, user.id, None, "revoke_all")
    log_event(db, "sessions_revoked_all", request, user.id, f"count={count}")
    clear_auth_cookies(response)
    return RevokeResult(revoked=count, message="全部设备已退出，请重新登录")


@router.get("/events")
def recent_events(db: DbSession, user: CurrentUser, limit: int = 20):
    """当前账号的最近安全事件（仅本人可见）。"""
    from sqlalchemy import select

    from app.models import SecurityEvent

    limit = max(1, min(limit, 100))
    stmt = (
        select(SecurityEvent)
        .where(SecurityEvent.user_id == user.id)
        .order_by(SecurityEvent.created_at.desc())
        .limit(limit)
    )
    return [
        {
            "event": e.event,
            "detail": e.detail,
            "ip": e.ip_address,
            "at": e.created_at,
            "expired": False if e.created_at else True,
        }
        for e in db.scalars(stmt)
    ]
