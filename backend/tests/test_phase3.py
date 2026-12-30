"""第三阶段：账号安全与设备管理的真实行为测试。"""

import os
from urllib.parse import quote
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select, text

from app.config import settings
from app.models import SecurityEvent, UserSession
from app.sessions import utcnow

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _set_cookie_headers(res) -> list[str]:
    return res.headers.get_list("set-cookie")


# ---------- Cookie 安全属性 ----------

def test_login_sets_httponly_samesite_cookies(client, user_factory):
    user = user_factory()
    res = client.post("/api/v1/auth/login", json={"email": user["email"], "password": user["password"]})
    assert res.status_code == 200
    cookies = " ".join(_set_cookie_headers(res)).lower()
    assert "yanai_access=" in cookies and "httponly" in cookies
    assert "samesite=lax" in cookies
    # CSRF cookie 必须能被前端 JS 读到，所以不能是 HttpOnly
    csrf_line = [c for c in _set_cookie_headers(res) if c.lower().startswith("yanai_csrf=")]
    assert csrf_line and "httponly" not in csrf_line[0].lower()


def test_production_mode_marks_cookies_secure(client, user_factory, monkeypatch):
    monkeypatch.setattr(settings, "cookie_secure", True)
    user = user_factory()
    res = client.post("/api/v1/auth/login", json={"email": user["email"], "password": user["password"]})
    assert all("secure" in c.lower() for c in _set_cookie_headers(res) if c.lower().startswith("yanai_"))


# ---------- CSRF ----------

def test_write_requests_require_csrf_header(user_factory):
    user = user_factory()
    c = user["client"]
    no_header = c.post("/api/v1/conversations", json={"title": "无 CSRF"})
    assert no_header.status_code == 403 and "CSRF" in no_header.json()["detail"]

    wrong = c.post("/api/v1/conversations", json={"title": "错 CSRF"},
                   headers={"X-CSRF-Token": "forged-token"})
    assert wrong.status_code == 403

    ok = c.post("/api/v1/conversations", json={"title": "正确 CSRF"}, headers=user["w"])
    assert ok.status_code == 201
    # 读操作不需要 CSRF
    assert c.get("/api/v1/conversations").status_code == 200


# ---------- 会话列表与设备信息 ----------

def test_session_list_shows_device_platform_and_current(user_factory, client_factory):
    user = user_factory(device="Windows 桌面端", platform="Windows")
    phone = client_factory()
    login = phone.post("/api/v1/auth/login",
                       json={"email": user["email"], "password": user["password"]},
                       headers={"X-Device-Name": "iPhone 15", "X-Device-Platform": "iOS",
                                "X-CSRF-Token": user["csrf"]})
    assert login.status_code == 200

    rows = user["client"].get("/api/v1/sessions").json()
    assert len(rows) == 2
    by_name = {r["device_name"]: r for r in rows}
    assert by_name["Windows 桌面端"]["current"] is True
    assert by_name["iPhone 15"]["current"] is False
    assert by_name["iPhone 15"]["platform"] == "iOS"
    for r in rows:
        assert r["created_at"] and r["last_active_at"] and r["expires_at"]


# ---------- 撤销：远程退出、退出其他、退出全部 ----------

def test_remote_logout_kills_target_device(user_factory, client_factory):
    user = user_factory(device="桌面端")
    phone = client_factory()
    phone.post("/api/v1/auth/login", json={"email": user["email"], "password": user["password"]},
               headers={"X-Device-Name": quote("旧手机"), "X-CSRF-Token": user["csrf"]})
    assert phone.get("/api/v1/auth/me").status_code == 200

    target = [r for r in user["client"].get("/api/v1/sessions").json() if r["device_name"] == "旧手机"][0]
    res = user["client"].delete(f"/api/v1/sessions/{target['id']}", headers=user["w"])
    assert res.status_code == 200 and res.json()["revoked"] == 1

    # 被撤销设备的 access token 立刻失效，refresh 也无法复活
    assert phone.get("/api/v1/auth/me").status_code == 401
    assert phone.post("/api/v1/auth/refresh",
                    headers={"X-CSRF-Token": phone.cookies.get("yanai_csrf")}).status_code == 401
    # 自己的会话不受影响
    assert user["client"].get("/api/v1/auth/me").status_code == 200


def test_revoke_others_keeps_current(user_factory, client_factory):
    user = user_factory(device="主力机")
    other = client_factory()
    other.post("/api/v1/auth/login", json={"email": user["email"], "password": user["password"]},
               headers={"X-Device-Name": quote("临时机"), "X-CSRF-Token": user["csrf"]})
    res = user["client"].post("/api/v1/sessions/revoke-others", headers=user["w"])
    assert res.status_code == 200 and res.json()["revoked"] == 1
    assert other.get("/api/v1/auth/me").status_code == 401
    assert user["client"].get("/api/v1/auth/me").status_code == 200
    assert len(user["client"].get("/api/v1/sessions").json()) == 1


def test_revoke_all_logs_everything_out(user_factory, client_factory):
    user = user_factory(device="设备A")
    b = client_factory()
    b.post("/api/v1/auth/login", json={"email": user["email"], "password": user["password"]},
           headers={"X-Device-Name": quote("设备B"), "X-CSRF-Token": user["csrf"]})
    res = user["client"].post("/api/v1/sessions/revoke-all", headers=user["w"])
    assert res.status_code == 200 and res.json()["revoked"] == 2
    assert user["client"].get("/api/v1/auth/me").status_code == 401
    assert b.get("/api/v1/auth/me").status_code == 401


# ---------- 用户只能管理自己的会话 ----------

def test_sessions_are_isolated_between_accounts(db_session, user_factory):
    a = user_factory(device="A 的手机")
    b = user_factory(device="B 的手机")
    b_sessions = b["client"].get("/api/v1/sessions").json()
    assert len(b_sessions) == 1
    assert a["client"].get("/api/v1/sessions").json()[0]["id"] != b_sessions[0]["id"]

    # A 拿 B 的 session id 去撤销 → 404，且 B 仍然在线
    assert a["client"].delete(f"/api/v1/sessions/{b_sessions[0]['id']}", headers=a["w"]).status_code == 404
    assert b["client"].get("/api/v1/auth/me").status_code == 200
    # A 的 revoke-others 不会波及 B
    a["client"].post("/api/v1/sessions/revoke-others", headers=a["w"])
    assert b["client"].get("/api/v1/auth/me").status_code == 200


# ---------- Token 刷新 ----------

def test_refresh_rotates_token_and_blocks_replay(user_factory, client_factory):
    user = user_factory()
    c = client_factory()
    c.post("/api/v1/auth/login", json={"email": user["email"], "password": user["password"]},
           headers={"X-CSRF-Token": user["csrf"]})
    old_refresh = c.cookies.get("yanai_refresh")
    assert old_refresh

    res = c.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": c.cookies.get("yanai_csrf")})
    assert res.status_code == 200
    new_refresh = c.cookies.get("yanai_refresh")
    assert new_refresh and new_refresh != old_refresh

    # 用旧 refresh 重放必须失败（会话里的哈希已被轮换）
    replay = client_factory()
    replay.cookies.set("yanai_refresh", old_refresh)
    replay.cookies.set("yanai_csrf", c.cookies.get("yanai_csrf"))
    assert replay.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": c.cookies.get("yanai_csrf")}).status_code == 401


def test_access_token_expiry_then_refresh_recovers(user_factory, monkeypatch):
    user = user_factory()
    c = user["client"]
    original = settings.access_token_expire_minutes
    monkeypatch.setattr(settings, "access_token_expire_minutes", -1)
    # 重新签发一个已过期的 access token
    login = c.post("/api/v1/auth/login", json={"email": user["email"], "password": user["password"]},
                   headers={"X-CSRF-Token": user["csrf"]})
    assert login.status_code == 200
    assert c.get("/api/v1/auth/me").status_code == 401
    monkeypatch.setattr(settings, "access_token_expire_minutes", original)
    assert c.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": c.cookies.get("yanai_csrf")}).status_code == 200
    assert c.get("/api/v1/auth/me").status_code == 200


def test_session_expiry_rejects_both_token_types(db_session, user_factory):
    user = user_factory()
    c = user["client"]
    row = db_session.execute(select(UserSession).where(UserSession.id == user["session_id"])).scalar_one()
    row.expires_at = utcnow() - timedelta(minutes=1)
    db_session.commit()
    assert c.get("/api/v1/auth/me").status_code == 401
    assert c.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": c.cookies.get("yanai_csrf")}).status_code == 401


# ---------- 设备数量上限 ----------

def test_max_five_devices(user_factory, client_factory):
    user = user_factory(device="设备1")
    clients = [user["client"]]
    for i in range(2, 6):
        c = client_factory()
        res = c.post("/api/v1/auth/login", json={"email": user["email"], "password": user["password"]},
                     headers={"X-Device-Name": quote(f"设备{i}"), "X-CSRF-Token": user["csrf"]})
        assert res.status_code == 200, res.text
        clients.append(c)
    assert len(user["client"].get("/api/v1/sessions").json()) == 5

    sixth = client_factory()
    over = sixth.post("/api/v1/auth/login", json={"email": user["email"], "password": user["password"]},
                      headers={"X-Device-Name": quote("设备6"), "X-CSRF-Token": user["csrf"]})
    assert over.status_code == 409 and "5 台" in over.json()["detail"]
    assert 401 == sixth.get("/api/v1/auth/me").status_code

    # 退出一台之后可以再登录
    first_other = [r for r in user["client"].get("/api/v1/sessions").json() if r["device_name"] == "设备2"][0]
    user["client"].delete(f"/api/v1/sessions/{first_other['id']}", headers=user["w"])
    again = client_factory()
    assert again.post("/api/v1/auth/login", json={"email": user["email"], "password": user["password"]},
                      headers={"X-Device-Name": quote("设备6"), "X-CSRF-Token": user["csrf"]}).status_code == 200


# ---------- 改密撤销其他会话 ----------

def test_change_password_revokes_other_sessions(user_factory, client_factory):
    user = user_factory(device="主力机")
    other = client_factory()
    other.post("/api/v1/auth/login", json={"email": user["email"], "password": user["password"]},
               headers={"X-Device-Name": quote("其他机"), "X-CSRF-Token": user["csrf"]})
    res = user["client"].post("/api/v1/auth/change-password",
                              json={"current_password": user["password"], "new_password": "NewYanai2026pw"},
                              headers=user["w"])
    assert res.status_code == 200 and res.json()["revoked_others"] == 1
    assert other.get("/api/v1/auth/me").status_code == 401
    assert user["client"].get("/api/v1/auth/me").status_code == 200
    # 旧密码失效、新密码可登录
    fresh = client_factory()
    assert fresh.post("/api/v1/auth/login", json={"email": user["email"], "password": user["password"]}).status_code == 401
    assert fresh.post("/api/v1/auth/login", json={"email": user["email"], "password": "NewYanai2026pw"}).status_code == 200


def test_change_password_requires_correct_current_password(user_factory):
    user = user_factory()
    res = user["client"].post("/api/v1/auth/change-password",
                              json={"current_password": "wrongpass1", "new_password": "NewYanai2026pw"},
                              headers=user["w"])
    assert res.status_code == 400


# ---------- 登录失败限制 ----------

def test_login_failures_lock_the_account(client, db_session, user_factory):
    user = user_factory()
    for _ in range(5):
        assert client.post("/api/v1/auth/login",
                           json={"email": user["email"], "password": "wrong-pass1"}).status_code == 401
    locked = client.post("/api/v1/auth/login", json={"email": user["email"], "password": "wrong-pass1"})
    assert locked.status_code == 429 and locked.headers.get("retry-after")
    # 锁定期间即使密码正确也拒绝，避免被用来探测
    assert client.post("/api/v1/auth/login",
                       json={"email": user["email"], "password": user["password"]}).status_code == 429

    db_session.execute(text("update login_throttle set locked_until = now() - interval '1 second'"))
    db_session.commit()
    assert client.post("/api/v1/auth/login",
                       json={"email": user["email"], "password": user["password"]}).status_code == 200
    # 成功登录会清空失败计数
    assert db_session.execute(text("select count(*) from login_throttle")).scalar_one() == 0


# ---------- 密码强度 ----------

@pytest.mark.parametrize("bad", ["12345678", "abcdefgh", "abc123", "password", "yanai1234"])
def test_weak_passwords_rejected_on_register(client, bad):
    res = client.post("/api/v1/auth/register", json={"email": "weak@example.com", "password": bad})
    assert res.status_code == 422


def test_password_over_72_bytes_rejected_instead_of_truncated(client):
    """超 72 字节的密码明确拒绝（422），不再“截断后照样能注册”。"""
    base = "A1" + "x" * 70                    # 正好 72 字节
    pw_a = base + "tail-alpha-9"              # 85 字节
    pw_b = base + "tail-bravo-8"              # 前 72 字节与 pw_a 相同
    assert pw_a[:72] == pw_b[:72]
    for pw in (pw_a, pw_b):
        res = client.post("/api/v1/auth/register",
                          json={"email": "longpw@example.com", "password": pw})
        assert res.status_code == 422
        assert "72" in res.json()["detail"]


def test_password_at_72_bytes_accepted_and_73_bytes_cannot_login(client):
    """正好 72 字节可注册；前 72 字节相同的 73 字节密码不能登录（截断等价彻底消失）。"""
    exact = "A1" + "x" * 70                   # 正好 72 字节
    longer = exact + "x"                       # 73 字节，前 72 字节与 exact 完全相同
    assert exact[:72] == longer[:72]
    reg = client.post("/api/v1/auth/register", json={"email": "longpw2@example.com", "password": exact})
    assert reg.status_code == 201
    client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": reg.json()["csrf_token"]})
    assert client.post("/api/v1/auth/login",
                       json={"email": "longpw2@example.com", "password": longer}).status_code == 401
    assert client.post("/api/v1/auth/login",
                       json={"email": "longpw2@example.com", "password": exact}).status_code == 200


# ---------- 安全日志 ----------

def test_security_events_are_recorded(db_session, user_factory):
    user = user_factory()
    user["client"].post("/api/v1/auth/logout", headers=user["w"])
    events = [e.event for e in db_session.execute(select(SecurityEvent)).scalars().all()]
    assert "register" in events and "logout" in events

    client2 = user["client"]
    client2.post("/api/v1/auth/login", json={"email": user["email"], "password": "wrong-pass1"})
    db_session.expire_all()
    events = [e.event for e in db_session.execute(select(SecurityEvent)).scalars().all()]
    assert "login_failed" in events


def test_events_endpoint_scoped_to_self(user_factory):
    a = user_factory()
    b = user_factory()
    a["client"].post("/api/v1/auth/logout", headers=a["w"])
    b_events = b["client"].get("/api/v1/sessions/events").json()
    assert all(e["event"] != "logout" for e in b_events)


# ---------- 生产环境缺少密钥拒绝启动 ----------

def test_production_without_secret_key_refuses_to_start():
    env = {**os.environ, "ENVIRONMENT": "production", "SECRET_KEY": ""}
    result = subprocess.run(
        [sys.executable, "-c", "import app.config; print(app.config.settings.secret_key)"],
        cwd=BACKEND_DIR, env=env, capture_output=True, text=True,
    )
    assert result.returncode != 0
    assert "SECRET_KEY" in (result.stderr + result.stdout)


def test_production_with_strong_key_boots_and_uses_secure_cookies():
    env = {**os.environ, "ENVIRONMENT": "production", "SECRET_KEY": "p" * 64}
    result = subprocess.run(
        [sys.executable, "-c",
         "from app.config import settings; print(len(settings.secret_key), settings.secure_cookies)"],
        cwd=BACKEND_DIR, env=env, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "64 True"
