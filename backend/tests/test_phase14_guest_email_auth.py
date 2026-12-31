"""第十四阶段：访客身份 + 邮箱验证码 / 登录链接（免密主登录）+ 访客升级不丢数据。

所有用例都在真实 PostgreSQL 上跑，走真实 Alembic 迁移，不 mock 数据库。
"""

import os
from datetime import datetime, timedelta, timezone

os.environ.setdefault("SECRET_KEY", "test-secret-key-0123456789abcdef0123456789abcdef")

from app.config import settings  # noqa: E402
from app.models import EmailLoginCode, User  # noqa: E402

NATIVE = {"X-Device-Platform": "ios"}


def _guest(c):
    res = c.post("/api/v1/auth/guest", headers=NATIVE)
    assert res.status_code == 201, res.text
    return res.json()


def _auth(body):
    return {"Authorization": f"Bearer {body['access_token']}", **NATIVE}


def _code(c, email: str, purpose: str = "login") -> str:
    res = c.post("/api/v1/auth/email/code", json={"email": email, "purpose": purpose})
    assert res.status_code == 200, res.text
    code = res.json()["dev_code"]
    assert code and len(code) == 6, "开发环境应回传验证码用于真实登录测试"
    return code


# ---------- 访客 ----------


def test_guest_can_use_app_without_signup(client_factory):
    c = client_factory()
    body = _guest(c)
    assert body["user"]["is_guest"] is True
    assert body["user"]["email"] is None
    assert body["access_token"]
    # 访客能正常建会话（真实业务写入，不是假页面）
    res = c.post("/api/v1/conversations", json={"title": "访客的第一段对话"}, headers=_auth(body))
    assert res.status_code == 201, res.text
    me = c.get("/api/v1/auth/me", headers=_auth(body))
    assert me.status_code == 200 and me.json()["is_guest"] is True


def test_guest_login_returns_native_refresh_token(client_factory):
    c = client_factory()
    body = _guest(c)
    assert body["refresh_token"], "原生客户端需要 refresh_token 才能保持登录"


# ---------- 邮箱验证码登录 ----------


def test_email_code_login_creates_passwordless_account(client_factory):
    c = client_factory()
    email = "code-login@example.com"
    code = _code(c, email)
    res = c.post("/api/v1/auth/email/verify", json={"email": email, "code": code}, headers=NATIVE)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["user"]["email"] == email
    assert body["user"]["is_guest"] is False
    assert body["access_token"] and body["refresh_token"]


def test_wrong_code_is_rejected(client_factory):
    c = client_factory()
    email = "wrong-code@example.com"
    real = _code(c, email)
    wrong = "000000" if real != "000000" else "111111"
    res = c.post("/api/v1/auth/email/verify", json={"email": email, "code": wrong})
    assert res.status_code == 400
    assert "验证码不正确" in res.json()["detail"]


def test_code_is_single_use(client_factory):
    c = client_factory()
    email = "single-use@example.com"
    code = _code(c, email)
    assert c.post("/api/v1/auth/email/verify", json={"email": email, "code": code}).status_code == 200
    again = c.post("/api/v1/auth/email/verify", json={"email": email, "code": code})
    assert again.status_code == 400


def test_expired_code_is_rejected(client_factory, db_session):
    c = client_factory()
    email = "expired@example.com"
    code = _code(c, email)
    row = db_session.query(EmailLoginCode).order_by(EmailLoginCode.id.desc()).first()
    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.commit()
    res = c.post("/api/v1/auth/email/verify", json={"email": email, "code": code})
    assert res.status_code == 400
    assert "已过期" in res.json()["detail"]


def test_code_locks_after_max_attempts(client_factory):
    c = client_factory()
    email = "lock@example.com"
    code = _code(c, email)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(settings.email_code_max_attempts):
        c.post("/api/v1/auth/email/verify", json={"email": email, "code": wrong})
    res = c.post("/api/v1/auth/email/verify", json={"email": email, "code": code})
    assert res.status_code == 429


def test_send_rate_limited(client_factory):
    c = client_factory()
    email = "flood@example.com"
    for _ in range(settings.email_send_max_per_window):
        assert c.post("/api/v1/auth/email/code", json={"email": email}).status_code == 200
    res = c.post("/api/v1/auth/email/code", json={"email": email})
    assert res.status_code == 429
    assert "频繁" in res.json()["detail"]


def test_production_without_smtp_fails_closed(client_factory, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "smtp_host", "")
    c = client_factory()
    res = c.post("/api/v1/auth/email/code", json={"email": "prod@example.com"})
    assert res.status_code == 503
    assert "邮件服务" in res.json()["detail"]


# ---------- 访客升级正式账号：数据不能丢 ----------


def test_guest_upgrade_keeps_conversations_and_messages(client_factory, db_session):
    c = client_factory()
    guest = _guest(c)
    headers = _auth(guest)
    conv = c.post("/api/v1/conversations", json={"title": "升级前的对话"}, headers=headers)
    assert conv.status_code == 201, conv.text
    cid = conv.json()["id"]
    msg = c.post(
        f"/api/v1/conversations/{cid}/messages",
        json={"role": "user", "content": "升级前写的内容"},
        headers=headers,
    )
    assert msg.status_code == 201, msg.text
    guest_id = guest["user"]["id"]

    email = "upgrade@example.com"
    code = _code(c, email, purpose="upgrade")
    res = c.post(
        "/api/v1/auth/email/verify",
        json={"email": email, "code": code, "upgrade": True},
        headers=headers,
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["user"]["id"] == guest_id, "升级必须是同一行原地升级，不能新建账号"
    assert body["user"]["email"] == email
    assert body["user"]["is_guest"] is False

    # 用升级后的身份重新读对话与消息
    after = c.get(f"/api/v1/conversations/{cid}", headers=_auth(body))
    assert after.status_code == 200, after.text
    msgs = c.get(f"/api/v1/conversations/{cid}", headers=_auth(body)).json()
    assert any("升级前写的内容" in m["content"] for m in msgs.get("messages", [])), msgs


def test_upgrade_requires_identity(client_factory):
    c = client_factory()
    email = "no-identity@example.com"
    code = _code(c, email, purpose="upgrade")
    res = c.post("/api/v1/auth/email/verify", json={"email": email, "code": code, "upgrade": True})
    assert res.status_code == 401


def test_upgrade_rejects_email_bound_to_other_account(client_factory):
    c = client_factory()
    taken = "taken@example.com"
    c.post(
        "/api/v1/auth/register",
        json={"email": taken, "password": "yanai2026pass"},
    )
    guest = _guest(c)
    code = _code(c, taken, purpose="upgrade")
    res = c.post(
        "/api/v1/auth/email/verify",
        json={"email": taken, "code": code, "upgrade": True},
        headers=_auth(guest),
    )
    assert res.status_code == 409
    assert "已绑定其他账号" in res.json()["detail"]


def test_existing_password_account_can_still_login(client_factory):
    c = client_factory()
    email = "password-login@example.com"
    c.post("/api/v1/auth/register", json={"email": email, "password": "yanai2026pass"})
    res = c.post("/api/v1/auth/login", json={"email": email, "password": "yanai2026pass"})
    assert res.status_code == 200, res.text


# ---------- 登录链接 ----------


def test_magic_link_login_and_single_use(client_factory):
    c = client_factory()
    email = "link@example.com"
    res = c.post("/api/v1/auth/email/link", json={"email": email})
    assert res.status_code == 200, res.text
    url = res.json()["dev_url"]
    assert url and "token=" in url
    token = url.split("token=")[1]
    ok = c.post("/api/v1/auth/email/link/verify", json={"token": token}, headers=NATIVE)
    assert ok.status_code == 200, ok.text
    assert ok.json()["user"]["email"] == email
    again = c.post("/api/v1/auth/email/link/verify", json={"token": token})
    assert again.status_code == 400


def test_magic_link_bad_token(client_factory):
    c = client_factory()
    res = c.post("/api/v1/auth/email/link/verify", json={"token": "not-a-real-token-xxxx"})
    assert res.status_code == 400


# ---------- 预留第三方登录 ----------


def test_reserved_oauth_providers_are_explicitly_disabled(client_factory):
    c = client_factory()
    for provider in ("apple", "google", "passkey"):
        res = c.post(f"/api/v1/auth/oauth/{provider}/start")
        assert res.status_code == 501, res.text
        assert "未启用" in res.json()["detail"]
    assert c.post("/api/v1/auth/oauth/wechat/start").status_code == 404


# ---------- 保持登录：原生刷新 ----------


def test_native_refresh_without_cookie(client_factory):
    c = client_factory()
    guest = _guest(c)
    fresh = client_factory()  # 全新客户端，没有 Cookie，模拟 App 重启
    res = fresh.post(
        "/api/v1/auth/refresh",
        headers={**NATIVE, "X-Refresh-Token": guest["refresh_token"]},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["access_token"]
    assert body["refresh_token"] and body["refresh_token"] != guest["refresh_token"]
    me = fresh.get("/api/v1/auth/me", headers=_auth(body))
    assert me.status_code == 200


def test_refresh_rejects_bogus_token(client_factory):
    c = client_factory()
    res = c.post("/api/v1/auth/refresh", headers={"X-Refresh-Token": "bogus"})
    assert res.status_code == 401


def test_guest_row_is_marked_in_db(client_factory, db_session):
    c = client_factory()
    body = _guest(c)
    row = db_session.get(User, body["user"]["id"])
    assert row is not None and row.is_guest is True and row.email is None and row.password_hash is None
