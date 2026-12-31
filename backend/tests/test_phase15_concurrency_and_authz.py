"""第十五阶段补充：创始人初始化与设备迁移的并发、越权边界（真实 PostgreSQL）。"""

import os
import threading

os.environ.setdefault("SECRET_KEY", "test-secret-key-0123456789abcdef0123456789abcdef")

from sqlalchemy import select  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import User  # noqa: E402

TOKEN = "founder-concurrent-token-0123456789"
NATIVE = {"X-Device-Platform": "ios"}


def _h(body):
    return {"Authorization": f"Bearer {body['access_token']}", **NATIVE}


def _guest(c):
    return c.post("/api/v1/auth/guest", headers=NATIVE).json()


def test_two_parallel_founder_inits_only_one_wins(client_factory, monkeypatch):
    monkeypatch.setattr(settings, "founder_init_token", TOKEN)
    barrier = threading.Barrier(2)
    results: list[int] = []
    lock = threading.Lock()

    def attempt(email: str) -> None:
        c = client_factory()
        barrier.wait()
        res = c.post("/api/v1/founder/init", json={"email": email, "token": TOKEN})
        with lock:
            results.append(res.status_code)

    threads = [
        threading.Thread(target=attempt, args=("founder-a@example.com",)),
        threading.Thread(target=attempt, args=("founder-b@example.com",)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(results) == [200, 409], f"并发初始化必须一成一败，实际 {results}"
    with SessionLocal() as db:
        founders = db.scalars(select(User).where(User.role == "founder")).all()
        assert len(founders) == 1


def test_two_parallel_claims_of_same_code_only_one_gets_session(client_factory):
    old = client_factory()
    old_auth = _guest(old)
    new_a = client_factory()
    ticket = new_a.post(
        "/api/v1/auth/device-transfer/request", json={"device_name": "新设备"}, headers=NATIVE
    ).json()
    assert old.post(f"/api/v1/auth/device-transfer/{ticket['code']}/approve", headers=_h(old_auth)).status_code == 200

    barrier = threading.Barrier(2)
    results: list[int] = []
    lock = threading.Lock()

    def claim() -> None:
        c = client_factory()
        barrier.wait()
        res = c.post(
            f"/api/v1/auth/device-transfer/{ticket['code']}/claim",
            json={"claim_token": ticket["claim_token"]},
            headers=NATIVE,
        )
        with lock:
            results.append(res.status_code)

    threads = [threading.Thread(target=claim), threading.Thread(target=claim)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results.count(200) == 1, f"同一口令只能被认领一次，实际 {results}"
    assert all(code in (200, 409, 403) for code in results)


def test_guest_cannot_use_founder_apis(client_factory):
    c = client_factory()
    guest = _guest(c)
    assert c.get("/api/v1/founder/overview", headers=_h(guest)).status_code == 403
    assert c.get("/api/v1/founder/admins", headers=_h(guest)).status_code == 403
    assert c.post("/api/v1/founder/admins", json={"email": "x@example.com"}, headers=_h(guest)).status_code == 403
    assert c.delete("/api/v1/founder/admins/1", headers=_h(guest)).status_code == 403


def test_anonymous_status_does_not_leak_founder_identity(client_factory, monkeypatch):
    monkeypatch.setattr(settings, "founder_init_token", TOKEN)
    c = client_factory()
    c.post("/api/v1/founder/init", json={"email": "secret-founder@example.com", "token": TOKEN})
    body = client_factory().get("/api/v1/founder/status")
    assert body.status_code == 200
    text = body.text
    assert "secret-founder@example.com" not in text
    assert "founder_email" not in text
    assert set(body.json().keys()) == {"initialized", "can_initialize"}


def test_guest_cannot_forge_role_via_profile_style_params(client_factory):
    """普通接口不接受 role 参数：即使客户端硬塞，也只会得到普通身份。"""
    c = client_factory()
    res = c.post(
        "/api/v1/auth/guest",
        json={"role": "founder", "is_founder": True},
        headers=NATIVE,
    )
    assert res.status_code == 201
    user_id = res.json()["user"]["id"]
    with SessionLocal() as db:
        assert db.get(User, user_id).role == "user"
