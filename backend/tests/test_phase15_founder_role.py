"""第十五阶段：创始人（唯一超级管理员）一次性初始化、权限边界、审计与永久免费。"""

import os

os.environ.setdefault("SECRET_KEY", "test-secret-key-0123456789abcdef0123456789abcdef")

import pytest  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

from app import quota  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import SecurityEvent, User  # noqa: E402

TOKEN = "founder-test-token-0123456789abcdef"


def _h(body):
    return {"Authorization": f"Bearer {body['access_token']}"}


def _guest(c):
    res = c.post("/api/v1/auth/guest", headers={"X-Device-Platform": "ios"})
    assert res.status_code == 201, res.text
    return res.json()


def _email_user(c, email):
    code = c.post("/api/v1/auth/email/code", json={"email": email}).json()
    res = c.post("/api/v1/auth/email/verify", json={"email": email, "code": code["dev_code"]})
    assert res.status_code == 200, res.text
    return res.json()


def _init(c, email="founder@example.com", token=TOKEN):
    return c.post("/api/v1/founder/init", json={"email": email, "token": token})


def test_init_refused_when_server_token_not_configured(client_factory, monkeypatch):
    monkeypatch.setattr(settings, "founder_init_token", "")
    c = client_factory()
    res = _init(c)
    assert res.status_code == 503, res.text
    assert "YANAI_FOUNDER_INIT_TOKEN" in res.json()["detail"]


def test_status_before_init_and_wrong_token_denied(client_factory, monkeypatch):
    monkeypatch.setattr(settings, "founder_init_token", TOKEN)
    c = client_factory()
    status_data = c.get("/api/v1/founder/status").json()
    assert status_data["initialized"] is False
    assert "founder_email" not in status_data, "未认证接口不得泄露创始人邮箱"

    res = _init(c, token="wrong-token-000000000000")
    assert res.status_code == 403, res.text
    assert c.get("/api/v1/founder/status").json()["initialized"] is False

    with SessionLocal() as db:
        events = db.scalars(select(SecurityEvent.event).where(SecurityEvent.event == "founder_init_denied")).all()
    assert events, "拒绝也要留审计"


def test_init_succeeds_once_and_cannot_repeat(client_factory, monkeypatch):
    monkeypatch.setattr(settings, "founder_init_token", TOKEN)
    c = client_factory()
    res = _init(c)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["role"] == "founder"

    status_data = c.get("/api/v1/founder/status").json()
    assert status_data["initialized"] is True
    assert "founder_email" not in status_data, "未认证接口不得泄露创始人邮箱"
    assert "founder@example.com" not in str(status_data)

    again = _init(c, email="someone-else@example.com")
    assert again.status_code == 409, again.text

    with SessionLocal() as db:
        founders = db.scalars(select(User).where(User.role == "founder")).all()
        assert len(founders) == 1
        assert founders[0].email == "founder@example.com"
        assert founders[0].password_hash is None, "创始人不需要预置密码"


def test_init_token_never_returns_in_response(client_factory, monkeypatch):
    monkeypatch.setattr(settings, "founder_init_token", TOKEN)
    c = client_factory()
    body = _init(c).json()
    assert TOKEN not in str(body)
    assert "token" not in body


def test_regular_register_and_guest_can_never_be_admin(client_factory):
    c = client_factory()
    user = _email_user(c, "normal@example.com")
    guest = _guest(c)
    with SessionLocal() as db:
        assert db.get(User, user["user"]["id"]).role == "user"
        assert db.get(User, guest["user"]["id"]).role == "user"


def test_only_founder_can_view_overview_and_manage_admins(client_factory, monkeypatch):
    monkeypatch.setattr(settings, "founder_init_token", TOKEN)
    c = client_factory()
    normal = _email_user(c, "normal2@example.com")
    res = c.get("/api/v1/founder/overview", headers=_h(normal))
    assert res.status_code == 403, res.text

    _init(c)
    founder_session = _email_user(c, "founder@example.com")
    overview = c.get("/api/v1/founder/overview", headers=_h(founder_session))
    assert overview.status_code == 200, overview.text
    data = overview.json()
    assert data["billing_enabled"] is False
    assert data["users"]["founders"] == 1
    assert data["users"]["total"] >= 2
    assert "content" in data and "model_usage" in data

    granted = c.post("/api/v1/founder/admins", json={"email": "normal2@example.com"}, headers=_h(founder_session))
    assert granted.status_code == 200, granted.text
    assert granted.json()["role"] == "admin"

    # 管理员依旧看不到创始人概览，也不能自己授予权限
    assert c.get("/api/v1/founder/overview", headers=_h(normal)).status_code == 403
    assert c.post(
        "/api/v1/founder/admins", json={"email": "normal2@example.com"}, headers=_h(normal)
    ).status_code == 403

    admins = c.get("/api/v1/founder/admins", headers=_h(founder_session)).json()["items"]
    admin_id = [a for a in admins if a["role"] == "admin"][0]["user_id"]
    revoked = c.delete(f"/api/v1/founder/admins/{admin_id}", headers=_h(founder_session))
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["role"] == "user"


def test_founder_cannot_be_revoked(client_factory, monkeypatch):
    monkeypatch.setattr(settings, "founder_init_token", TOKEN)
    c = client_factory()
    _init(c)
    session = _email_user(c, "founder@example.com")
    with SessionLocal() as db:
        founder_id = db.scalar(select(User.id).where(User.role == "founder"))
    res = c.delete(f"/api/v1/founder/admins/{founder_id}", headers=_h(session))
    assert res.status_code == 400, res.text


def test_founder_is_permanently_free_even_when_quota_exhausted(client_factory, monkeypatch):
    monkeypatch.setattr(settings, "founder_init_token", TOKEN)
    monkeypatch.setitem(quota.FREE_TIER, "daily_calls", 0)
    monkeypatch.setitem(quota.FREE_TIER, "daily_tokens", 0)
    c = client_factory()
    guest = _guest(c)
    _init(c)
    founder_session = _email_user(c, "founder@example.com")

    with SessionLocal() as db:
        founder_id = founder_session["user"]["id"]
        guest_id = guest["user"]["id"]
        assert quota.chat_budget_problem(db, founder_id) is None
        assert quota.upload_budget_problem(db, founder_id, 10**12) is None
        assert quota.chat_budget_problem(db, guest_id) is not None
        assert quota.upload_budget_problem(db, guest_id, 10**12) is not None


def test_database_allows_only_one_founder(client_factory, monkeypatch):
    monkeypatch.setattr(settings, "founder_init_token", TOKEN)
    c = client_factory()
    _init(c)
    with SessionLocal() as db:
        db.add(User(email="second-founder@example.com", display_name="假创始人", role="founder"))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
