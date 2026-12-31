"""Cookie / CSRF 处理。"""

import secrets

from fastapi import Request, Response, status
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import settings

ACCESS_COOKIE = "yanai_access"
REFRESH_COOKIE = "yanai_refresh"
CSRF_COOKIE = "yanai_csrf"
CSRF_HEADER = "x-csrf-token"

_CSRF_EXEMPT = {"/api/v1/auth/login", "/api/v1/auth/register"}
_UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def _set(response: Response, key: str, value: str, max_age: int, http_only: bool) -> None:
    response.set_cookie(
        key=key,
        value=value,
        max_age=max_age,
        httponly=http_only,
        secure=settings.secure_cookies,
        samesite="lax",
        path="/",
    )


def set_auth_cookies(response: Response, access_token: str, refresh_token: str, csrf_token: str) -> None:
    _set(response, ACCESS_COOKIE, access_token, settings.access_token_expire_minutes * 60, True)
    _set(response, REFRESH_COOKIE, refresh_token, settings.refresh_token_expire_days * 86400, True)
    # CSRF token 必须能被前端 JS 读取（双提交模式），所以不是 HttpOnly
    _set(response, CSRF_COOKIE, csrf_token, settings.refresh_token_expire_days * 86400, False)


def clear_auth_cookies(response: Response) -> None:
    for key in (ACCESS_COOKIE, REFRESH_COOKIE, CSRF_COOKIE):
        response.delete_cookie(key, path="/", secure=settings.secure_cookies, httponly=key != CSRF_COOKIE, samesite="lax")


class CSRFMiddleware(BaseHTTPMiddleware):
    """双提交校验：写操作必须带 X-CSRF-Token，且与 Cookie 中值一致。"""

    async def dispatch(self, request: Request, call_next):
        if request.method in _UNSAFE and request.url.path.startswith("/api/v1"):
            # 设备端接口用设备 Bearer 令牌认证，不依赖用户 Cookie，因此不适用 CSRF 双提交
            is_agent_api = request.url.path.startswith("/api/v1/agent/")
            # 原生客户端用 Bearer 令牌认证（不靠 Cookie 自动携带），双提交对它没有防护意义
            is_bearer = bool((request.headers.get("authorization") or "").lower().startswith("bearer "))
            if request.url.path not in _CSRF_EXEMPT and not is_agent_api and not is_bearer:
                cookie = request.cookies.get(CSRF_COOKIE)
                header = request.headers.get(CSRF_HEADER)
                if not cookie or not header or not secrets.compare_digest(cookie, header):
                    from fastapi.responses import JSONResponse

                    return JSONResponse({"detail": "CSRF 校验失败，请刷新页面后重试"}, status_code=status.HTTP_403_FORBIDDEN)
        return await call_next(request)
