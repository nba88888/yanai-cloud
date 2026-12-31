"""第十三阶段：原生客户端令牌通道（Bearer）——Web 仍走 Cookie，移动端走 Bearer。

覆盖：登录返回 access_token、Bearer 可读接口、Bearer 可写接口（免 CSRF 双提交）、
失效/伪造令牌拒绝、会话撤销后拒绝、Cookie 通道不被破坏。
"""

import os

import pytest

os.environ.setdefault("SECRET_KEY", "test-secret-key-0123456789abcdef0123456789abcdef")


def _register(client, email: str = "native@example.com"):
    res = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "yanai2026pass", "display_name": "原生用户"},
        headers={"X-Device-Platform": "ios"},
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_login_returns_access_token(client_factory):
    c = client_factory()
    body = _register(c)
    assert body["access_token"], "原生客户端需要拿到访问令牌"
    assert body["access_token"].count(".") == 2
    assert body["csrf_token"]


def test_bearer_reads_without_cookie(client_factory):
    c = client_factory()
    token = _register(c)["access_token"]
    fresh = client_factory()  # 全新客户端，没有任何 Cookie
    res = fresh.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200, res.text
    assert res.json()["email"] == "native@example.com"


def test_bearer_write_needs_no_csrf(client_factory):
    c = client_factory()
    token = _register(c)["access_token"]
    fresh = client_factory()
    res = fresh.post(
        "/api/v1/conversations",
        json={"title": "来自手机"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code in (200, 201), res.text

    res = fresh.post(
        "/api/v1/chat/stream",
        json={"conversation_id": res.json()["id"], "content": "手机端发的消息", "model_slug": "groq/gpt-oss-120b"},
        headers={"Authorization": f"Bearer {token}"},
    )
    # 没有配置 Key 时应是 409/402 这类业务错误，而不是 401/403
    assert res.status_code not in (401, 403), res.text


def test_invalid_bearer_is_rejected(client_factory):
    fresh = client_factory()
    res = fresh.get("/api/v1/auth/me", headers={"Authorization": "Bearer not-a-real-token"})
    assert res.status_code == 401


def test_revoked_session_bearer_is_rejected(client_factory):
    c = client_factory()
    token = _register(c, "revoke-native@example.com")["access_token"]
    fresh = client_factory()
    assert fresh.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    # 在同一个会话上用 Bearer 登出
    out = fresh.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert out.status_code == 200, out.text
    assert fresh.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_cookie_path_still_enforced_for_csrf(client_factory):
    """Web 端（无 Bearer）写操作仍必须带 CSRF token，不能被令牌通道放水。"""
    c = client_factory()
    _register(c, "cookie-user@example.com")
    res = c.post("/api/v1/conversations", json={"title": "无 csrf"})
    assert res.status_code == 403
    assert "CSRF" in res.text
