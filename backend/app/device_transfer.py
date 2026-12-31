"""匿名身份跨设备迁移（旧设备一次性二维码授权新设备）。

安全约束（本轮加固重点）：
* 口令 8 位、5 分钟、一次性；数据库只存 HMAC，明文只在发起时回一次；
* 批准必须"数据库原子条件更新"：`UPDATE ... WHERE status='pending' AND expires_at > now()`
  只有第一个账号能写成功，之后任何账号都无法覆盖 approved_by_user_id；
* 预览、批准、认领都有节流：同 IP 错误次数超限后 429 并写审计，避免枚举口令；
* 单个口令的错误认领次数有上限，超限直接锁定该口令（status='locked'）；
* 认领要同时校验：认领密匙、状态、批准人、过期时间、一次性（不能换出第二个会话）。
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
from app.models import DeviceTransferRequest, LoginThrottle, User
from app.sessions import client_ip, create_session, log_event

TRANSFER_TTL_SECONDS = 300
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 去掉容易看错的 I/O/0/1
THROTTLE_PREFIX = "transfer"


def _now() -> datetime:
    return datetime.now(timezone.utc)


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


# ---------- 节流 ----------


def _throttle_key(scope: str, ident: str) -> str:
    return f"{THROTTLE_PREFIX}:{scope}:{ident}"[:320]


def _check_throttle(db: Session, scope: str, ident: str) -> None:
    row = db.get(LoginThrottle, _throttle_key(scope, ident))
    if row is None or row.locked_until is None:
        return
    locked = row.locked_until
    if locked.tzinfo is None:
        locked = locked.replace(tzinfo=timezone.utc)
    if locked > _now():
        remain = max(int((locked - _now()).total_seconds()), 1)
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"尝试次数过多，请在 {remain} 秒后再试。为了保护你的身份，这台设备已被临时限制。",
            {"Retry-After": str(remain)},
        )


def _record_throttle_failure(db: Session, scope: str, ident: str, limit: int) -> int:
    key = _throttle_key(scope, ident)
    row = db.get(LoginThrottle, key)
    if row is None:
        row = LoginThrottle(key=key, failures=1)
        db.add(row)
    else:
        row.failures += 1
    if row.failures >= limit:
        row.locked_until = _now() + timedelta(minutes=settings.transfer_throttle_lock_minutes)
    db.commit()
    return row.failures


def _clear_throttle(db: Session, scope: str, ident: str) -> None:
    row = db.get(LoginThrottle, _throttle_key(scope, ident))
    if row is not None:
        db.delete(row)
        db.commit()


def _ip(request: Request) -> str:
    return client_ip(request) or "unknown"


# ---------- 发起 ----------


def request_transfer(db: Session, request: Request, device_name: str, platform: str) -> dict:
    code = _new_code()
    claim_token = secrets.token_urlsafe(32)
    now = _now()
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


def _find(db: Session, code: str) -> DeviceTransferRequest | None:
    return db.scalar(
        select(DeviceTransferRequest).where(DeviceTransferRequest.code_hash == _hmac(normalize_code(code)))
    )


# ---------- 预览（旧设备，需登录） ----------


def preview_transfer(db: Session, request: Request, code: str) -> dict:
    ident = _ip(request)
    _check_throttle(db, "preview", ident)
    row = _find(db, code)
    if row is None:
        failures = _record_throttle_failure(db, "preview", ident, settings.transfer_preview_ip_max_failures)
        log_event(db, "device_transfer_preview_miss", request, detail=f"不存在口令，第 {failures} 次（IP 节流）")
        raise HTTPException(status.HTTP_404_NOT_FOUND, "口令不存在或已失效")
    if row.status == "pending" and row.expires_at <= _now():
        row.status = "expired"
        db.commit()
        raise HTTPException(status.HTTP_410_GONE, "口令已过期，请在新设备上重新发起")
    if row.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "该口令已被使用或已失效，请在新设备上重新发起")
    remaining = int((row.expires_at - _now()).total_seconds())
    return {
        "transfer_id": row.id,
        "device_name": row.device_name,
        "platform": row.platform,
        "remaining_seconds": max(remaining, 0),
    }


# ---------- 批准（旧设备，需登录，原子条件更新） ----------


def approve_transfer(db: Session, request: Request, code: str, user: User) -> dict:
    ident = f"user-{user.id}"
    _check_throttle(db, "approve", ident)
    row = _find(db, code)
    if row is None:
        _record_throttle_failure(db, "approve", ident, settings.transfer_claim_ip_max_failures)
        log_event(db, "device_transfer_approve_denied", request, user_id=user.id, detail="口令不存在")
        raise HTTPException(status.HTTP_404_NOT_FOUND, "口令不存在或已失效")

    now = _now()
    # 原子条件更新：只有 pending 且未过期的那一行能被第一个账号改成功。
    # 竞争失败的一方 rowcount=0，approved_by_user_id 绝不会被后到的人覆盖。
    result = db.execute(
        update(DeviceTransferRequest)
        .where(
            DeviceTransferRequest.id == row.id,
            DeviceTransferRequest.status == "pending",
            DeviceTransferRequest.expires_at > now,
        )
        .values(status="approved", approved_by_user_id=user.id, approved_at=now)
    )
    if result.rowcount != 1:
        db.rollback()
        fresh = db.get(DeviceTransferRequest, row.id)
        if fresh is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "口令不存在或已失效")
        if fresh.status == "pending" and fresh.expires_at <= now:
            db.execute(
                update(DeviceTransferRequest)
                .where(DeviceTransferRequest.id == fresh.id, DeviceTransferRequest.status == "pending")
                .values(status="expired")
            )
            db.commit()
            raise HTTPException(status.HTTP_410_GONE, "口令已过期，请在新设备上重新发起")
        if fresh.status == "approved" and fresh.approved_by_user_id not in (None, user.id):
            _record_throttle_failure(db, "approve", ident, settings.transfer_claim_ip_max_failures)
            log_event(
                db,
                "device_transfer_approve_conflict",
                request,
                user_id=user.id,
                detail=f"transfer_id={fresh.id} 已被其他账号批准",
            )
            raise HTTPException(status.HTTP_409_CONFLICT, "这个口令已经被另一个账号批准了，不能覆盖他人授权")
        raise HTTPException(status.HTTP_409_CONFLICT, "该口令已被使用或已失效，请在新设备上重新发起")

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


def cancel_transfer(db: Session, request: Request, code: str, user: User) -> dict:
    """旧设备撤回授权（或新设备取消后由旧设备清理）。"""
    row = _find(db, code)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "口令不存在或已失效")
    if row.approved_by_user_id not in (None, user.id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "这不是你批准的设备，无法撤回")
    result = db.execute(
        update(DeviceTransferRequest)
        .where(DeviceTransferRequest.id == row.id, DeviceTransferRequest.status.in_(("pending", "approved")))
        .values(status="cancelled")
    )
    db.commit()
    if result.rowcount != 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "该授权已经完成或失效，不能再撤回")
    log_event(db, "device_transfer_cancelled", request, user_id=user.id, detail=f"transfer_id={row.id}")
    return {"ok": True, "message": "已撤回这次授权，新设备不会登录。"}


# ---------- 认领（新设备，凭认领密匙） ----------


def claim_transfer(db: Session, request: Request, code: str, claim_token: str):
    ident = _ip(request)
    _check_throttle(db, "claim", ident)

    row = _find(db, code)
    if row is None:
        failures = _record_throttle_failure(db, "claim", ident, settings.transfer_claim_ip_max_failures)
        log_event(db, "device_transfer_claim_miss", request, detail=f"不存在口令，第 {failures} 次（IP 节流）")
        raise HTTPException(status.HTTP_404_NOT_FOUND, "口令不存在或已失效")

    # 认领密匙不匹配：按"这一条口令"计数，超过上限直接锁定，防暴力猜 key
    if not hmac.compare_digest(row.claim_hash, _hmac(claim_token or "")):
        row.claim_attempts += 1
        attempts = row.claim_attempts
        if attempts >= settings.transfer_claim_max_attempts:
            row.status = "locked"
            db.commit()
            log_event(
                db,
                "device_transfer_locked",
                request,
                detail=f"transfer_id={row.id} 错误认领 {attempts} 次，已锁定",
            )
            _record_throttle_failure(db, "claim", ident, settings.transfer_claim_ip_max_failures)
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS, "认领凭证错误次数过多，这个口令已被锁定，请在新设备上重新发起"
            )
        db.commit()
        failures = _record_throttle_failure(db, "claim", ident, settings.transfer_claim_ip_max_failures)
        log_event(
            db,
            "device_transfer_claim_denied",
            request,
            detail=f"transfer_id={row.id} 认领凭证不匹配，第 {attempts} 次（IP 第 {failures} 次）",
        )
        raise HTTPException(status.HTTP_403_FORBIDDEN, "认领凭证不正确，请在新设备上重新发起")

    if row.status == "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "旧设备还没有授权，请先在旧设备上确认")
    if row.status == "locked":
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "这个口令已被锁定，请在新设备上重新发起")
    if row.status != "approved" or row.approved_by_user_id is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "该授权已失效，请在新设备上重新发起")
    if row.expires_at <= _now():
        db.execute(
            update(DeviceTransferRequest)
            .where(DeviceTransferRequest.id == row.id, DeviceTransferRequest.status == "approved")
            .values(status="expired")
        )
        db.commit()
        raise HTTPException(status.HTTP_410_GONE, "授权已过期，请重新发起")

    owner = db.get(User, row.approved_by_user_id)
    if owner is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "授权用户不存在，请重新发起")

    # 一次性：只有把 approved 改成 claimed 的那一次算成功；同时要求 session_id 仍为空
    claimed = db.execute(
        update(DeviceTransferRequest)
        .where(
            DeviceTransferRequest.id == row.id,
            DeviceTransferRequest.status == "approved",
            DeviceTransferRequest.session_id.is_(None),
        )
        .values(status="claimed")
    )
    if claimed.rowcount != 1:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "该口令已经被人使用，请在新设备上重新发起")

    session, refresh_token = create_session(db, owner.id, request)
    row.session_id = session.id
    db.commit()
    _clear_throttle(db, "claim", ident)
    log_event(db, "device_transfer_claimed", request, user_id=owner.id, detail=f"transfer_id={row.id}")
    return owner, session, refresh_token
