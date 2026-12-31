"""第十五阶段：匿名身份跨设备迁移（旧设备一次性二维码授权新设备）

规则：
* 新设备发起迁移，只拿到一个 8 位一次性口令 + 自己保存的认领密匙（claim_token），口令 5 分钟失效；
* 只有已登录的旧设备能批准；新设备用认领密匙换到属于自己的登录会话，因此全程不需要邮箱密码；
* 口令与认领密匙在数据库里只存 HMAC 哈希，泄露数据库也拿不到可用的口令；
* 口令一次性使用，认领成功后立即作废；任何一步失败都写审计。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import settings
from app.models import DeviceTransferRequest, User
from app.sessions import create_session, log_event

TRANSFER_TTL_SECONDS = 300
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 去掉容易看错的 I/O/0/1


def _hmac(value: str) -> str:
    key = settings.secret_key.encode()
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()


def _new_code() -> str:
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def normalize_code(raw: str) -> str:
    code = (raw or "").strip().upper().replace(" ", "")
    if "-" not in code and len(code) == 8:
        code = f"{code[:4]}-{code[4:]}"
    return code


def request_transfer(db: Session, request: Request, device_name: str, platform: str) -> dict:
    code = _new_code()
    claim_token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    row = DeviceTransferRequest(
        code_hash=_hmac(code),
        claim_hash=_hmac(claim_token),
        device_name=(device_name or "新设备")[:64],
        platform=(platform or "unknown")[:16],
        status="pending",
        created_at=now,
        expires_at=now + timedelta(seconds=TRANSFER_TTL_SECONDS),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    log_event(db, "device_transfer_requested", request, detail=f"transfer_id={row.id} platform={row.platform}")
    return {
        "transfer_id": row.id,
        "code": code,
        "claim_token": claim_token,
        "expires_in": TRANSFER_TTL_SECONDS,
        "qr_payload": f"yanai://device-transfer?code={code}",
        "message": "请在已登录的旧设备上打开盐AI，用「授权新设备」扫码或输入这串口令。",
    }


def _load(db: Session, code: str) -> DeviceTransferRequest:
    row = db.scalar(
        select(DeviceTransferRequest).where(DeviceTransferRequest.code_hash == _hmac(normalize_code(code)))
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "口令不存在或已失效")
    if row.status == "pending" and row.expires_at <= datetime.now(timezone.utc):
        row.status = "expired"
        db.commit()
        raise HTTPException(status.HTTP_410_GONE, "口令已过期，请在新设备上重新发起")
    if row.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "该口令已被使用或已失效，请在新设备上重新发起")
    return row


def preview_transfer(db: Session, code: str) -> dict:
    row = _load(db, code)
    remaining = int((row.expires_at - datetime.now(timezone.utc)).total_seconds())
    return {
        "transfer_id": row.id,
        "device_name": row.device_name,
        "platform": row.platform,
        "remaining_seconds": max(remaining, 0),
    }


def approve_transfer(db: Session, request: Request, code: str, user: User) -> dict:
    row = _load(db, code)
    row.status = "approved"
    row.approved_by_user_id = user.id
    row.approved_at = datetime.now(timezone.utc)
    db.commit()
    log_event(
        db, "device_transfer_approved", request, user_id=user.id, detail=f"transfer_id={row.id} 新设备={row.device_name}"
    )
    return {
        "ok": True,
        "transfer_id": row.id,
        "device_name": row.device_name,
        "message": "已授权。新设备会自动登录，聊天、记忆和文件都在同一身份下。",
    }


def claim_transfer(db: Session, request: Request, code: str, claim_token: str):
    # 行级锁：两台设备同时认领同一口令时，只有先拿到锁的那次能成功，另一次看到 claimed 被拒
    row = db.scalar(
        select(DeviceTransferRequest)
        .where(DeviceTransferRequest.code_hash == _hmac(normalize_code(code)))
        .with_for_update()
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "口令不存在或已失效")
    if not hmac.compare_digest(row.claim_hash, _hmac(claim_token or "")):
        log_event(db, "device_transfer_claim_denied", request, detail=f"transfer_id={row.id} 认领凭证不匹配")
        raise HTTPException(status.HTTP_403_FORBIDDEN, "认领凭证不正确，请在新设备上重新发起")
    if row.status == "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "旧设备还没有授权，请先在旧设备上确认")
    if row.status != "approved" or row.approved_by_user_id is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "该授权已失效，请在新设备上重新发起")
    if row.expires_at <= datetime.now(timezone.utc):
        row.status = "expired"
        db.commit()
        raise HTTPException(status.HTTP_410_GONE, "授权已过期，请重新发起")

    owner = db.get(User, row.approved_by_user_id)
    if owner is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "授权用户不存在，请重新发起")

    # 原子占位：只有把 approved 改成 claimed 的那一次才算认领成功，
    # 并发第二个人 rowcount=0，直接拒绝，绝不出现同一口令换出两个会话
    claimed = db.execute(
        update(DeviceTransferRequest)
        .where(DeviceTransferRequest.id == row.id, DeviceTransferRequest.status == "approved")
        .values(status="claimed")
    )
    if claimed.rowcount != 1:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "该口令已经被人使用，请在新设备上重新发起")

    session, refresh_token = create_session(db, owner.id, request)
    row.session_id = session.id
    db.commit()
    log_event(db, "device_transfer_claimed", request, user_id=owner.id, detail=f"transfer_id={row.id}")
    return owner, session, refresh_token
