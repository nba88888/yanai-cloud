from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import select

from app.auth_cookies import (
    CSRF_COOKIE,
    REFRESH_COOKIE,
    clear_auth_cookies,
    set_auth_cookies,
)
from app.config import settings
from app.deps import CurrentSession, CurrentUser, DbSession
from app.models import User
from app.schemas import AuthResult, ChangePasswordIn, LoginIn, RegisterIn, UserOut
from app.security import (
    create_access_token,
    hash_password,
    new_csrf_token,
    password_problem,
    verify_password,
)
from app.sessions import (
    check_locked,
    create_session,
    find_by_refresh,
    log_event,
    record_failure,
    record_success,
    revoke,
    revoke_others,
    rotate_refresh,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _issue(response: Response, db, user: User, raw_refresh: str, session_id: int) -> AuthResult:
    csrf = new_csrf_token()
    access = create_access_token(user.id, session_id)
    set_auth_cookies(response, access, raw_refresh, csrf)
    return AuthResult(
        user=UserOut.model_validate(user),
        csrf_token=csrf,
        expires_in=settings.access_token_expire_minutes * 60,
        session_id=session_id,
        access_token=access,
    )


@router.post("/register", response_model=AuthResult, status_code=status.HTTP_201_CREATED)
def register(payload: RegisterIn, request: Request, response: Response, db: DbSession):
    problem = password_problem(payload.password)
    if problem:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, problem)
    email = payload.email.lower().strip()
    exists = db.scalar(select(User.id).where(User.email == email))
    if exists:
        raise HTTPException(status.HTTP_409_CONFLICT, "该邮箱已注册")
    user = User(
        email=email,
        password_hash=hash_password(payload.password),
        display_name=(payload.display_name or email.split("@")[0])[:60],
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    session, raw_refresh = create_session(db, user.id, request)
    log_event(db, "register", request, user.id, f"session={session.id}")
    return _issue(response, db, user, raw_refresh, session.id)


@router.post("/login", response_model=AuthResult)
def login(payload: LoginIn, request: Request, response: Response, db: DbSession):
    email = payload.email.lower().strip()
    check_locked(db, email, request)
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not verify_password(payload.password, user.password_hash):
        record_failure(db, email, request)
        log_event(db, "login_failed", request, user.id if user else None, "密码或账号错误")
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "邮箱或密码不正确")
    record_success(db, email, request)
    session, raw_refresh = create_session(db, user.id, request)
    log_event(db, "login_success", request, user.id, f"session={session.id}")
    return _issue(response, db, user, raw_refresh, session.id)


@router.post("/refresh", response_model=AuthResult)
def refresh(request: Request, response: Response, db: DbSession):
    raw = request.cookies.get(REFRESH_COOKIE)
    if not raw:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "缺少刷新凭证，请重新登录")
    session = find_by_refresh(db, raw)
    if session is None:
        clear_auth_cookies(response)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "刷新凭证已失效，请重新登录")
    new_raw = rotate_refresh(db, session)
    user = db.get(User, session.user_id)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "用户不存在")
    return _issue(response, db, user, new_raw, session.id)


@router.post("/logout")
def logout(request: Request, response: Response, db: DbSession, user: CurrentUser, session: CurrentSession):
    revoke(db, session, "logout")
    db.commit()
    log_event(db, "logout", request, user.id, f"session={session.id}")
    clear_auth_cookies(response)
    return {"ok": True, "message": "已退出当前设备"}


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser):
    return user


@router.post("/change-password")
def change_password(
    payload: ChangePasswordIn, request: Request, response: Response, db: DbSession,
    user: CurrentUser, session: CurrentSession,
):
    if not verify_password(payload.current_password, user.password_hash):
        log_event(db, "change_password_failed", request, user.id, "当前密码错误")
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "当前密码不正确")
    if payload.current_password == payload.new_password:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "新密码不能与当前密码相同")
    problem = password_problem(payload.new_password)
    if problem:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, problem)
    user.password_hash = hash_password(payload.new_password)
    db.commit()
    revoked = revoke_others(db, user.id, session.id, "password_changed")
    log_event(db, "password_changed", request, user.id, f"revoked_others={revoked}")
    # 当前设备重新签发令牌，避免旧 refresh 继续有效
    raw = request.cookies.get(REFRESH_COOKIE)
    if raw:
        new_raw = rotate_refresh(db, session)
    else:
        new_raw = ""
    csrf = request.cookies.get(CSRF_COOKIE) or new_csrf_token()
    set_auth_cookies(response, create_access_token(user.id, session.id), new_raw, csrf)
    return {"ok": True, "revoked_others": revoked, "message": "密码已修改，其他设备已退出"}
