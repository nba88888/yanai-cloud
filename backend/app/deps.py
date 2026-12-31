from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.auth_cookies import ACCESS_COOKIE
from app.db import get_db
from app.models import User, UserSession
from app.security import decode_access_token
from app.sessions import get_valid_session, touch

DbSession = Annotated[Session, Depends(get_db)]


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detail)


def _bearer_token(request: Request) -> str | None:
    """原生客户端（iOS/Android/桌面）用 Authorization: Bearer <access_token> 认证。"""
    header = request.headers.get("authorization") or ""
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        return None
    return value.strip()


def get_current_session(db: DbSession, request: Request) -> tuple[User, UserSession]:
    # 显式 Authorization: Bearer 优先：原生客户端与网页同域并存时，以客户端主动送来的令牌为准
    token = _bearer_token(request) or request.cookies.get(ACCESS_COOKIE)
    if not token:
        raise _unauthorized("未登录或登录已过期")
    payload = decode_access_token(token)
    if payload is None:
        raise _unauthorized("登录已过期，请刷新或重新登录")
    user_id, session_id = payload.get("sub"), payload.get("sid")
    if not user_id or not session_id or not str(user_id).isdigit():
        raise _unauthorized("令牌无效")
    session = get_valid_session(db, int(session_id), int(user_id))
    if session is None:
        raise _unauthorized("该设备的登录已被撤销，请重新登录")
    user = db.get(User, int(user_id))
    if user is None:
        raise _unauthorized("用户不存在")
    touch(db, session)
    return user, session


def get_current_user(pair: Annotated[tuple[User, UserSession], Depends(get_current_session)]) -> User:
    return pair[0]


def require_current_session(pair: Annotated[tuple[User, UserSession], Depends(get_current_session)]) -> UserSession:
    return pair[1]


def get_optional_user(db: DbSession, request: Request) -> User | None:
    """可选身份：没登录返回 None，令牌无效也不报错。

    用于"访客升级正式账号"这类既能匿名发起、也能带身份发起的接口。
    """
    try:
        user, _session = get_current_session(db, request)
    except HTTPException:
        return None
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
OptionalUser = Annotated[User | None, Depends(get_optional_user)]
CurrentSession = Annotated[UserSession, Depends(require_current_session)]
