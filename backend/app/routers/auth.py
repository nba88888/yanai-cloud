from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import select

from app.auth_cookies import (
    CSRF_COOKIE,
    REFRESH_COOKIE,
    clear_auth_cookies,
    set_auth_cookies,
)
from app.config import settings
from app.deps import CurrentSession, CurrentUser, DbSession, OptionalUser
from app.email_auth import (
    MailerNotReady,
    consume_magic_link,
    issue_code,
    issue_magic_link,
    mailer_ready,
    send_email,
    verify_code,
)
from app.models import User
from app.schemas import (
    AuthResult,
    ChangePasswordIn,
    EmailCodeIn,
    EmailCodeOut,
    EmailVerifyIn,
    LoginIn,
    MagicLinkIn,
    MagicLinkOut,
    MagicLinkVerifyIn,
    RefreshIn,
    RegisterIn,
    UserOut,
)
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

# 预留的第三方登录方式：接口先占位，明确返回"未启用"，不假装可用
RESERVED_PROVIDERS = {
    "apple": "Apple 登录需要 Apple 开发者账号与 Service ID 配置，当前未启用",
    "google": "Google 登录需要 Google Cloud OAuth 客户端配置，当前未启用",
    "passkey": "Passkey 需要绑定正式域名与 WebAuthn 配置，当前未启用",
}


def _native_request(request: Request) -> bool:
    """原生客户端（iOS/Android/桌面）无法读 HttpOnly Cookie，需要拿到 refresh_token。"""
    return bool(request.headers.get("x-device-platform") or request.headers.get("x-native-client"))


def _issue(
    response: Response, db, user: User, raw_refresh: str, session_id: int, request: Request | None = None
) -> AuthResult:
    csrf = new_csrf_token()
    access = create_access_token(user.id, session_id)
    set_auth_cookies(response, access, raw_refresh, csrf)
    return AuthResult(
        user=UserOut.model_validate(user),
        csrf_token=csrf,
        expires_in=settings.access_token_expire_minutes * 60,
        session_id=session_id,
        access_token=access,
        refresh_token=raw_refresh if (request is not None and _native_request(request)) else None,
    )


def _start_session(db, user: User, request: Request) -> tuple[int, str]:
    session, raw_refresh = create_session(db, user.id, request)
    return session.id, raw_refresh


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
        is_guest=False,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    session_id, raw_refresh = _start_session(db, user, request)
    log_event(db, "register", request, user.id, f"session={session_id}")
    return _issue(response, db, user, raw_refresh, session_id, request)


@router.post("/guest", response_model=AuthResult, status_code=status.HTTP_201_CREATED)
def guest_login(request: Request, response: Response, db: DbSession):
    """首次打开即可体验：不填邮箱、不设密码，直接拿到一个访客身份。

    访客数据和正式账号在同一套表里，之后绑定邮箱只是把这一行原地升级，
    聊天、记忆、文件、设备的外键全部不变，因此升级不会丢任何数据。
    """
    user = User(email=None, password_hash=None, display_name="盐AI访客", is_guest=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    session_id, raw_refresh = _start_session(db, user, request)
    log_event(db, "guest_start", request, user.id, f"session={session_id}")
    return _issue(response, db, user, raw_refresh, session_id, request)


@router.post("/login", response_model=AuthResult)
def login(payload: LoginIn, request: Request, response: Response, db: DbSession):
    email = payload.email.lower().strip()
    check_locked(db, email, request)
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not user.password_hash or not verify_password(payload.password, user.password_hash):
        record_failure(db, email, request)
        log_event(db, "login_failed", request, user.id if user else None, "密码或账号错误")
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "邮箱或密码不正确")
    record_success(db, email, request)
    session_id, raw_refresh = _start_session(db, user, request)
    log_event(db, "login_success", request, user.id, f"session={session_id}")
    return _issue(response, db, user, raw_refresh, session_id, request)


@router.post("/refresh", response_model=AuthResult)
def refresh(
    request: Request, response: Response, db: DbSession, payload: RefreshIn | None = None
):
    """刷新凭证：Web 走 HttpOnly Cookie，原生客户端走请求体或 X-Refresh-Token 头。"""
    raw = (
        request.cookies.get(REFRESH_COOKIE)
        or request.headers.get("x-refresh-token")
        or (payload.refresh_token if payload else None)
    )
    if not raw:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "缺少刷新凭证，请重新登录")
    session = find_by_refresh(db, raw)
    if session is None:
        clear_auth_cookies(response)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "登录状态已过期，请重新登录")
    new_raw = rotate_refresh(db, session)
    user = db.get(User, session.user_id)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "用户不存在")
    return _issue(response, db, user, new_raw, session.id, request)


# ---------- 邮箱验证码 / 登录链接（主登录方式，免密） ----------


def _require_mailer() -> None:
    if not mailer_ready():
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "邮件服务尚未配置，暂时无法发送验证码；请先用邮箱密码登录",
        )


@router.post("/email/code", response_model=EmailCodeOut)
def send_email_code(payload: EmailCodeIn, db: DbSession):
    _require_mailer()
    email = payload.email.lower().strip()
    try:
        code, _row = issue_code(db, email, payload.purpose)
    except PermissionError as exc:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(exc)) from exc
    subject = "盐AI 登录验证码"
    body = (
        f"你的盐AI 登录验证码是：{code}\n\n"
        f"{settings.email_code_ttl_seconds // 60} 分钟内有效，请勿转发给他人。\n"
        f"不是你本人操作可以忽略这封邮件。"
    )
    try:
        send_email(email, subject, body)
    except MailerNotReady as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    return EmailCodeOut(
        message=f"验证码已发送至 {email}，{settings.email_code_ttl_seconds // 60} 分钟内有效",
        dev_code=None if settings.is_production else code,
    )


@router.post("/email/verify", response_model=AuthResult)
def verify_email_code(
    payload: EmailVerifyIn,
    request: Request,
    response: Response,
    db: DbSession,
    user: OptionalUser,
):
    email = payload.email.lower().strip()
    purpose = "upgrade" if payload.upgrade else "login"
    result = verify_code(db, email, payload.code, purpose)
    if result == "expired":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "验证码已过期，请重新获取")
    if result == "locked":
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "验证码尝试次数过多，请重新获取")
    if result != "ok":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "验证码不正确")

    if payload.upgrade:
        if user is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "请先用访客身份进入，再绑定邮箱")
        if user.email and user.email != email:
            raise HTTPException(status.HTTP_409_CONFLICT, "当前账号已绑定其他邮箱")
        taken = db.scalar(select(User.id).where(User.email == email, User.id != user.id))
        if taken:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "该邮箱已绑定其他账号，请直接用该邮箱登录"
            )
        user.email = email
        user.is_guest = False
        if not user.display_name or user.display_name == "盐AI访客":
            user.display_name = email.split("@")[0][:60]
        db.commit()
        db.refresh(user)
        session_id, raw_refresh = _start_session(db, user, request)
        log_event(db, "guest_upgraded", request, user.id, f"email={email} session={session_id}")
        return _issue(response, db, user, raw_refresh, session_id, request)

    account = db.scalar(select(User).where(User.email == email))
    if account is None:
        # 免密账号：没有密码，需要时可在登录后设置
        account = User(
            email=email,
            password_hash=None,
            display_name=email.split("@")[0][:60],
            is_guest=False,
        )
        db.add(account)
        db.commit()
        db.refresh(account)
        log_event(db, "email_register", request, account.id, "通过邮箱验证码创建账号")
    session_id, raw_refresh = _start_session(db, account, request)
    log_event(db, "email_login", request, account.id, f"session={session_id}")
    return _issue(response, db, account, raw_refresh, session_id, request)


@router.post("/email/link", response_model=MagicLinkOut)
def send_magic_link(payload: MagicLinkIn, db: DbSession):
    _require_mailer()
    email = payload.email.lower().strip()
    base = settings.effective_magic_link_base_url
    if settings.is_production and not base.lower().startswith("https://"):
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "未配置正式的 HTTPS 登录链接地址：请设置 PUBLIC_WEB_URL 或 MAGIC_LINK_BASE_URL 为 https:// 开头。",
        )
    try:
        token = issue_magic_link(db, email)
    except PermissionError as exc:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(exc)) from exc
    url = f"{base}?token={token}"
    body = (
        "点击下面的链接即可直接登录盐AI，链接 15 分钟内有效、只能用一次：\n\n"
        f"{url}\n\n如果不是你本人操作，可以忽略这封邮件。"
    )
    try:
        send_email(email, "盐AI 登录链接", body)
    except MailerNotReady as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    return MagicLinkOut(
        message=f"登录链接已发送至 {email}",
        dev_url=None if settings.is_production else url,
    )


@router.post("/email/link/verify", response_model=AuthResult)
def verify_magic_link(
    payload: MagicLinkVerifyIn, request: Request, response: Response, db: DbSession
):
    email = consume_magic_link(db, payload.token)
    if email is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "登录链接已失效，请重新获取")
    account = db.scalar(select(User).where(User.email == email))
    if account is None:
        account = User(email=email, password_hash=None, display_name=email.split("@")[0][:60], is_guest=False)
        db.add(account)
        db.commit()
        db.refresh(account)
    session_id, raw_refresh = _start_session(db, account, request)
    log_event(db, "magic_link_login", request, account.id, f"session={session_id}")
    return _issue(response, db, account, raw_refresh, session_id, request)


@router.post("/oauth/{provider}/start")
def oauth_start(provider: str):
    reason = RESERVED_PROVIDERS.get(provider.lower())
    if reason is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "不支持该登录方式")
    raise HTTPException(status.HTTP_501_NOT_IMPLEMENTED, reason)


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
    if not user.password_hash or not verify_password(payload.current_password, user.password_hash):
        log_event(db, "change_password_failed", request, user.id, "当前密码错误或未设置密码")
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "当前密码不正确（免密登录的账号还没有密码）")
    if payload.current_password == payload.new_password:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "新密码不能与当前密码相同")
    problem = password_problem(payload.new_password)
    if problem:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, problem)
    user.password_hash = hash_password(payload.new_password)
    db.commit()
    revoked = revoke_others(db, user.id, session.id, "password_changed")
    log_event(db, "password_changed", request, user.id, f"revoked_others={revoked}")
    raw = request.cookies.get(REFRESH_COOKIE)
    new_raw = rotate_refresh(db, session) if raw else ""
    csrf = request.cookies.get(CSRF_COOKIE) or new_csrf_token()
    set_auth_cookies(response, create_access_token(user.id, session.id), new_raw, csrf)
    return {"ok": True, "revoked_others": revoked, "message": "密码已修改，其他设备已退出"}
