"""设备端（桌面 Agent / Bridge）接口：配对注册、心跳、领取任务、回传结果。

认证方式与网页不同：这里不用 Cookie，用设备自己的 Bearer 令牌（只存 SHA-256）。
这些接口不做 CSRF 双提交校验——请求里没有用户 Cookie，也就没有 CSRF 的前提。
"""

import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select

from app import devices as svc
from app.db import SessionLocal
from app.models import DeviceAgent, DevicePairCode, DeviceTask, User
from app.schemas import DeviceRegisterIn, DeviceTaskResultIn
from app.sessions import log_event

router = APIRouter(prefix="/api/v1/agent", tags=["agent"])


def _now() -> datetime:
    return datetime.now(timezone.utc)


def current_device(
    request: Request,
    authorization: str | None = Header(default=None),
) -> DeviceAgent:
    """从 Bearer 令牌解析设备。令牌无效/设备撤销一律 401，不泄露是哪一种。"""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "缺少设备令牌")
    raw = authorization.split(" ", 1)[1].strip()
    if not raw.startswith(svc.AGENT_TOKEN_PREFIX):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "设备令牌无效")
    db = SessionLocal()
    try:
        device = db.execute(
            select(DeviceAgent).where(DeviceAgent.token_hash == svc.hash_secret(raw))
        ).scalar_one_or_none()
        if device is None or device.revoked_at is not None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "设备令牌无效或已被撤销")
        device.last_seen_at = _now()
        db.commit()
        # 离开会话前把需要的字段读出来，避免 DetachedInstanceError
        db.expunge(device)
    finally:
        db.close()
    return device


CurrentDevice = Depends(current_device)


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(payload: DeviceRegisterIn, request: Request):
    db = SessionLocal()
    try:
        code_hash = svc.hash_secret(svc.normalize_pair_code(payload.code))
        row = db.execute(select(DevicePairCode).where(DevicePairCode.code_hash == code_hash)).scalar_one_or_none()
        if row is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "配对码无效")
        if row.used_at is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "配对码已被使用")
        expires = row.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if expires <= _now():
            raise HTTPException(status.HTTP_409_CONFLICT, "配对码已过期，请在网页重新生成")
        user = db.get(User, row.user_id)
        if user is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "配对码无效")

        token = svc.new_agent_token()
        device = DeviceAgent(
            user_id=user.id,
            name=payload.name.strip()[:120],
            platform=(payload.platform or "")[:32] or None,
            agent_version=(payload.agent_version or "")[:32] or None,
            capabilities=json.dumps(payload.capabilities[:32], ensure_ascii=False),
            token_hash=svc.hash_secret(token),
            last_seen_at=_now(),
        )
        row.used_at = _now()
        db.add(device)
        db.commit()
        db.refresh(device)
        log_event(db, "device.registered", request, user.id, f"device={device.id} name={device.name}")
        return {
            "device_id": device.id,
            "device_token": token,
            "user_id": user.id,
            "note": "设备令牌只在这里返回一次，服务端只存 SHA-256；丢失需要重新配对",
        }
    finally:
        db.close()


@router.get("/me")
def whoami(device: DeviceAgent = CurrentDevice):
    return svc.device_out(device)


@router.post("/heartbeat")
def heartbeat(device: DeviceAgent = CurrentDevice):
    db = SessionLocal()
    try:
        pending = db.execute(
            select(DeviceTask).where(DeviceTask.device_id == device.id, DeviceTask.status == "queued")
        ).scalars().all()
        return {"ok": True, "queued": len(pending), "server_time": _now()}
    finally:
        db.close()


@router.post("/claim")
def claim(device: DeviceAgent = CurrentDevice):
    """领取一条已排队任务；没有任务时返回 204 语义（task=null）。"""
    db = SessionLocal()
    try:
        task = svc.claim_next_task(db, device)
        if task is None:
            return {"task": None}
        payload = svc.task_out(task)
        db.expunge(task)
        return {"task": payload}
    finally:
        db.close()


@router.post("/tasks/{task_uid}/result")
def submit_result(task_uid: str, payload: DeviceTaskResultIn, device: DeviceAgent = CurrentDevice):
    db = SessionLocal()
    try:
        task = db.execute(select(DeviceTask).where(DeviceTask.task_uid == task_uid)).scalar_one_or_none()
        if task is None or task.device_id != device.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "任务不存在")
        if task.status != "running":
            raise HTTPException(status.HTTP_409_CONFLICT, f"任务当前状态 {task.status} 不能回传结果")
        task.status = payload.status
        task.result = (payload.result or "")[: svc.MAX_RESULT_CHARS] or None
        task.error = (payload.error or "")[:2000] or None
        task.exit_code = payload.exit_code
        task.finished_at = _now()
        db.commit()
        out = svc.task_out(task)
        db.expunge(task)
        return out
    finally:
        db.close()
