"""第十五阶段：匿名身份跨设备迁移（旧设备一次性授权新设备，不丢聊天与记忆）。"""

import os

os.environ.setdefault("SECRET_KEY", "test-secret-key-0123456789abcdef0123456789abcdef")

from datetime import datetime, timedelta, timezone  # noqa: E402

from sqlalchemy import select  # noqa: E402

from app import device_transfer  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import DeviceTransferRequest, SecurityEvent  # noqa: E402

NATIVE = {"X-Device-Platform": "ios"}


def _items(payload):
    """接口有的返回列表、有的返回包裹对象，测试只关心里面的条目。"""
    if isinstance(payload, list):
        return payload
    for key in ("items", "messages", "conversations", "data"):
        if isinstance(payload.get(key), list):
            return payload[key]
    raise AssertionError(f"无法识别的响应结构：{payload}")


def _guest(c):
    res = c.post("/api/v1/auth/guest", headers=NATIVE)
    assert res.status_code == 201, res.text
    return res.json()


def _h(body):
    return {"Authorization": f"Bearer {body['access_token']}", **NATIVE}


def test_new_device_gets_same_identity_and_sees_old_chat(client_factory):
    old = client_factory()  # 旧设备
    old_auth = _guest(old)
    conv = old.post("/api/v1/conversations", json={"title": "旧设备里的对话"}, headers=_h(old_auth)).json()
    old.post(
        "/api/v1/conversations/%d/messages" % conv["id"],
        json={"role": "user", "content": "这是旧设备说过的话"},
        headers=_h(old_auth),
    )

    new = client_factory()  # 新设备：全新客户端，没有任何身份
    req = new.post(
        "/api/v1/auth/device-transfer/request",
        json={"device_name": "创始人的新 iPhone", "platform": "ios"},
        headers=NATIVE,
    )
    assert req.status_code == 201, req.text
    data = req.json()
    assert data["qr_payload"] == f"yanai://device-transfer?code={data['code']}"

    # 未授权前认领必须失败，且不会偷偷登录
    early = new.post(
        f"/api/v1/auth/device-transfer/{data['code']}/claim",
        json={"claim_token": data["claim_token"]},
        headers=NATIVE,
    )
    assert early.status_code == 409, early.text

    preview = old.get(f"/api/v1/auth/device-transfer/{data['code']}", headers=_h(old_auth))
    assert preview.status_code == 200, preview.text
    assert preview.json()["device_name"] == "创始人的新 iPhone"

    approve = old.post(f"/api/v1/auth/device-transfer/{data['code']}/approve", headers=_h(old_auth))
    assert approve.status_code == 200, approve.text

    claimed = new.post(
        f"/api/v1/auth/device-transfer/{data['code']}/claim",
        json={"claim_token": data["claim_token"]},
        headers=NATIVE,
    )
    assert claimed.status_code == 200, claimed.text
    new_auth = claimed.json()
    assert new_auth["refresh_token"], "原生客户端要能自己续期"
    assert new_auth["user"]["id"] == old_auth["user"]["id"], "必须是同一个匿名身份，不是新建账号"

    convs = new.get("/api/v1/conversations", headers=_h(new_auth)).json()
    convs = _items(convs)
    assert any(item["id"] == conv["id"] for item in convs), "新设备要能看到旧设备的对话"
    detail = new.get("/api/v1/conversations/%d" % conv["id"], headers=_h(new_auth)).json()
    msgs = detail["messages"] if isinstance(detail, dict) else detail
    assert any("旧设备说过的话" in m["content"] for m in msgs)

    # 口令一次性：重复认领被拒
    again = new.post(
        f"/api/v1/auth/device-transfer/{data['code']}/claim",
        json={"claim_token": data["claim_token"]},
        headers=NATIVE,
    )
    assert again.status_code == 409, again.text


def test_wrong_claim_token_cannot_steal_identity(client_factory):
    old = client_factory()
    old_auth = _guest(old)
    attacker = client_factory()
    req = attacker.post("/api/v1/auth/device-transfer/request", json={"device_name": "新设备"}, headers=NATIVE).json()
    old.post(f"/api/v1/auth/device-transfer/{req['code']}/approve", headers=_h(old_auth))

    thief = client_factory()
    res = thief.post(
        f"/api/v1/auth/device-transfer/{req['code']}/claim",
        json={"claim_token": "x" * 40},
        headers=NATIVE,
    )
    assert res.status_code == 403, res.text
    with SessionLocal() as db:
        events = db.scalars(
            select(SecurityEvent.event).where(SecurityEvent.event == "device_transfer_claim_denied")
        ).all()
    assert events, "越权尝试必须留审计"


def test_expired_code_rejected(client_factory):
    old = client_factory()
    old_auth = _guest(old)
    new = client_factory()
    req = new.post("/api/v1/auth/device-transfer/request", json={"device_name": "新设备"}, headers=NATIVE).json()
    with SessionLocal() as db:
        row = db.scalar(select(DeviceTransferRequest).where(DeviceTransferRequest.id == req["transfer_id"]))
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    res = old.post(f"/api/v1/auth/device-transfer/{req['code']}/approve", headers=_h(old_auth))
    assert res.status_code == 410, res.text


def test_approve_requires_login(client_factory):
    new = client_factory()
    req = new.post("/api/v1/auth/device-transfer/request", json={"device_name": "新设备"}, headers=NATIVE).json()
    res = new.post(f"/api/v1/auth/device-transfer/{req['code']}/approve")
    assert res.status_code == 401, res.text


def test_code_and_claim_are_hashed_in_database(client_factory):
    new = client_factory()
    req = new.post("/api/v1/auth/device-transfer/request", json={"device_name": "新设备"}, headers=NATIVE).json()
    with SessionLocal() as db:
        row = db.scalar(select(DeviceTransferRequest).where(DeviceTransferRequest.id == req["transfer_id"]))
        assert req["code"] not in row.code_hash
        assert req["claim_token"] not in row.claim_hash
        assert len(row.code_hash) == 64 and len(row.claim_hash) == 64
