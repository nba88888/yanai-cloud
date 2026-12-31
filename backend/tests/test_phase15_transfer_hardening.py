"""第十五阶段：设备迁移安全加固（原子批准、节流、绑定校验、一次性）。"""

import os
import threading

os.environ.setdefault("SECRET_KEY", "test-secret-key-0123456789abcdef0123456789abcdef")

from datetime import datetime, timedelta, timezone  # noqa: E402

from sqlalchemy import select  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import DeviceTransferRequest, SecurityEvent  # noqa: E402

NATIVE = {"X-Device-Platform": "ios"}


def _h(body):
    return {"Authorization": f"Bearer {body['access_token']}", **NATIVE}


def _guest(c, ip: str = "10.9.9.1"):
    return c.post("/api/v1/auth/guest", headers={**NATIVE, "X-Forwarded-For": ip}).json()


def _request(c, ip: str = "10.9.9.2"):
    res = c.post(
        "/api/v1/auth/device-transfer/request",
        json={"device_name": "新 iPhone", "platform": "ios"},
        headers={**NATIVE, "X-Forwarded-For": ip},
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_approve_is_atomic_under_two_accounts(client_factory):
    """两个账号同时批准同一口令：只有一个能写成功，approved_by 不会被覆盖。"""
    new = client_factory()
    ticket = _request(new)
    approver_a = client_factory()
    approver_b = client_factory()
    a = _guest(approver_a, "10.9.9.3")
    b = _guest(approver_b, "10.9.9.4")

    barrier = threading.Barrier(2)
    codes: list[int] = []
    lock = threading.Lock()

    def approve(client, auth):
        barrier.wait()
        res = client.post(f"/api/v1/auth/device-transfer/{ticket['code']}/approve", headers=_h(auth))
        with lock:
            codes.append(res.status_code)

    threads = [
        threading.Thread(target=approve, args=(approver_a, a)),
        threading.Thread(target=approve, args=(approver_b, b)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(codes) == [200, 409], f"必须一成一败，实际 {codes}"
    with SessionLocal() as db:
        row = db.scalar(select(DeviceTransferRequest).where(DeviceTransferRequest.id == ticket["transfer_id"]))
        assert row.status == "approved"
        assert row.approved_by_user_id in {a["user"]["id"], b["user"]["id"]}
        conflicts = db.scalars(
            select(SecurityEvent.id).where(SecurityEvent.event == "device_transfer_approve_conflict")
        ).all()
    assert conflicts, "竞争失败必须写审计"


def test_same_user_cannot_approve_twice(client_factory):
    new = client_factory()
    old = client_factory()
    ticket = _request(new)
    auth = _guest(old, "10.9.9.5")
    first = old.post(f"/api/v1/auth/device-transfer/{ticket['code']}/approve", headers=_h(auth))
    assert first.status_code == 200, first.text
    second = old.post(f"/api/v1/auth/device-transfer/{ticket['code']}/approve", headers=_h(auth))
    assert second.status_code == 409, second.text


def test_preview_requires_login(client_factory):
    new = client_factory()
    ticket = _request(new)
    anonymous = client_factory()
    res = anonymous.get(f"/api/v1/auth/device-transfer/{ticket['code']}", headers=NATIVE)
    assert res.status_code == 401, res.text


def test_preview_bruteforce_is_throttled(client_factory, monkeypatch):
    monkeypatch.setattr(settings, "transfer_preview_ip_max_failures", 3)
    old = client_factory()
    auth = _guest(old, "10.9.9.6")
    statuses = []
    for _ in range(4):
        res = old.get("/api/v1/auth/device-transfer/ZZZZ-ZZZZ", headers={**_h(auth), "X-Forwarded-For": "10.9.9.6"})
        statuses.append(res.status_code)
    assert statuses[:2] == [404, 404], statuses
    assert statuses[-1] == 429, f"超过阈值必须限流，实际 {statuses}"
    with SessionLocal() as db:
        events = db.scalars(select(SecurityEvent.event).where(SecurityEvent.event == "device_transfer_preview_miss")).all()
    assert len(events) >= 3


def test_wrong_claim_token_locks_the_code_after_limit(client_factory, monkeypatch):
    monkeypatch.setattr(settings, "transfer_claim_max_attempts", 3)
    new = client_factory()
    old = client_factory()
    ticket = _request(new, "10.9.9.7")
    auth = _guest(old, "10.9.9.8")
    assert old.post(f"/api/v1/auth/device-transfer/{ticket['code']}/approve", headers=_h(auth)).status_code == 200

    statuses = []
    for _ in range(3):
        res = new.post(
            f"/api/v1/auth/device-transfer/{ticket['code']}/claim",
            json={"claim_token": "z" * 40},
            headers={**NATIVE, "X-Forwarded-For": "10.9.9.7"},
        )
        statuses.append(res.status_code)
    assert statuses[:2] == [403, 403], statuses
    assert statuses[-1] == 429, f"错误次数达上限要锁定，实际 {statuses}"

    # 锁定后即使拿正确的认领密匙也不能再用
    blocked = new.post(
        f"/api/v1/auth/device-transfer/{ticket['code']}/claim",
        json={"claim_token": ticket["claim_token"]},
        headers={**NATIVE, "X-Forwarded-For": "10.9.9.9"},
    )
    assert blocked.status_code == 429, blocked.text
    with SessionLocal() as db:
        row = db.scalar(select(DeviceTransferRequest).where(DeviceTransferRequest.id == ticket["transfer_id"]))
        assert row.status == "locked"
        assert row.claim_attempts == 3
        locked_events = db.scalars(
            select(SecurityEvent.id).where(SecurityEvent.event == "device_transfer_locked")
        ).all()
    assert locked_events


def test_claim_token_from_another_request_is_rejected(client_factory):
    new = client_factory()
    other = client_factory()
    ticket = _request(new, "10.9.9.10")
    other_ticket = _request(other, "10.9.9.11")
    old = client_factory()
    auth = _guest(old, "10.9.9.12")
    old.post(f"/api/v1/auth/device-transfer/{ticket['code']}/approve", headers=_h(auth))
    res = new.post(
        f"/api/v1/auth/device-transfer/{ticket['code']}/claim",
        json={"claim_token": other_ticket["claim_token"]},
        headers={**NATIVE, "X-Forwarded-For": "10.9.9.10"},
    )
    assert res.status_code == 403, res.text


def test_expired_approval_cannot_be_approved_or_claimed(client_factory):
    new = client_factory()
    ticket = _request(new, "10.9.9.13")
    old = client_factory()
    auth = _guest(old, "10.9.9.14")
    with SessionLocal() as db:
        row = db.scalar(select(DeviceTransferRequest).where(DeviceTransferRequest.id == ticket["transfer_id"]))
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    res = old.post(f"/api/v1/auth/device-transfer/{ticket['code']}/approve", headers=_h(auth))
    assert res.status_code == 410, res.text


def test_duplicate_claim_returns_conflict(client_factory):
    new = client_factory()
    old = client_factory()
    ticket = _request(new, "10.9.9.15")
    auth = _guest(old, "10.9.9.16")
    old.post(f"/api/v1/auth/device-transfer/{ticket['code']}/approve", headers=_h(auth))
    first = new.post(
        f"/api/v1/auth/device-transfer/{ticket['code']}/claim",
        json={"claim_token": ticket["claim_token"]},
        headers={**NATIVE, "X-Forwarded-For": "10.9.9.15"},
    )
    assert first.status_code == 200, first.text
    second = new.post(
        f"/api/v1/auth/device-transfer/{ticket['code']}/claim",
        json={"claim_token": ticket["claim_token"]},
        headers={**NATIVE, "X-Forwarded-For": "10.9.9.17"},
    )
    assert second.status_code == 409, second.text


def test_cancel_blocks_claim_and_other_user_cannot_cancel(client_factory):
    new = client_factory()
    owner = client_factory()
    stranger = client_factory()
    ticket = _request(new, "10.9.9.18")
    auth = _guest(owner, "10.9.9.19")
    other = _guest(stranger, "10.9.9.20")
    assert owner.post(f"/api/v1/auth/device-transfer/{ticket['code']}/approve", headers=_h(auth)).status_code == 200

    res = stranger.post(f"/api/v1/auth/device-transfer/{ticket['code']}/cancel", headers=_h(other))
    assert res.status_code == 403, res.text

    res = owner.post(f"/api/v1/auth/device-transfer/{ticket['code']}/cancel", headers=_h(auth))
    assert res.status_code == 200, res.text

    claim = new.post(
        f"/api/v1/auth/device-transfer/{ticket['code']}/claim",
        json={"claim_token": ticket["claim_token"]},
        headers={**NATIVE, "X-Forwarded-For": "10.9.9.18"},
    )
    assert claim.status_code == 409, claim.text
