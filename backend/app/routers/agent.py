"""设备端（桌面 Agent / Bridge）接口：配对注册、心跳、领取任务、回传结果。

认证方式与网页不同：这里不用 Cookie，用设备自己的 Bearer 令牌（只存 SHA-256）。
这些接口不做 CSRF 双提交校验——请求里没有用户 Cookie，也就没有 CSRF 的前提。
"""

import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select, text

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
        # 原子认领：只有把 used_at 从 NULL 改成 now() 成功的那一个请求算配对成功。
        # 并发/重放同一配对码时，后到的请求拿不到行，直接失败，不会凭空多出一台设备。
        claimed = db.execute(
            text(
                "UPDATE device_pair_codes SET used_at = now() "
                "WHERE code_hash = :hash AND used_at IS NULL AND expires_at > now() "
                "RETURNING user_id"
            ),
            {"hash": code_hash},
        ).first()
        if claimed is None:
            db.rollback()
            row = db.execute(
                select(DevicePairCode).where(DevicePairCode.code_hash == code_hash)
            ).scalar_one_or_none()
            if row is None:
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, "配对码无效")
            if row.used_at is not None:
                log_event(db, "device.pair_code_replayed", request, row.user_id,
                          f"fingerprint={svc.pair_fingerprint(payload.code)}")
                raise HTTPException(status.HTTP_409_CONFLICT, "配对码已被使用")
            raise HTTPException(status.HTTP_409_CONFLICT, "配对码已过期，请在网页重新生成")
        user_id = int(claimed[0])
        user = db.get(User, user_id)
        if user is None:
            db.rollback()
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


@router.post("/token/rotate")
def rotate_token(request: Request, device: DeviceAgent = CurrentDevice):
    """设备自轮换令牌：旧令牌立即失效，明文只在这次响应里出现。

    用 token_hash 做条件更新，两个设备端同时轮换只有一个能成功，避免把令牌换成"中间态"。
    """
    db = SessionLocal()
    try:
        new_token = svc.new_agent_token()
        res = db.execute(
            text(
                "UPDATE device_agents SET token_hash = :new, token_rotated_at = now() "
                "WHERE id = :id AND token_hash = :old AND revoked_at IS NULL "
                "RETURNING id"
            ),
            {"new": svc.hash_secret(new_token), "id": device.id, "old": device.token_hash},
        ).first()
        if res is None:
            db.rollback()
            raise HTTPException(status.HTTP_409_CONFLICT, "令牌已被其他会话轮换，请用当前令牌重试")
        db.commit()
        log_event(db, "device.token_rotated", request, device.user_id,
                  f"device={device.id} fingerprint={svc.hash_secret(new_token)[:8]}")
        return {
            "device_id": device.id,
            "device_token": new_token,
            "note": "旧令牌已立即失效；新令牌只在本次响应里出现，请立刻替换本地保存的值",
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
        # 先把自己超时未回执的任务收掉：只读任务会重新排队，断线重连后还能再领到
        reaped = svc.reap_stale_tasks(db, device_id=device.id)
        queued = db.execute(
            select(DeviceTask).where(DeviceTask.device_id == device.id, DeviceTask.status == "queued")
        ).scalars().all()
        running = db.execute(
            select(DeviceTask).where(DeviceTask.device_id == device.id, DeviceTask.status == "running")
        ).scalars().all()
        return {
            "ok": True,
            "queued": len(queued),
            "running": [
                {
                    "task_uid": row.task_uid,
                    "kind": row.kind,
                    "attempts": row.attempts or 0,
                    "deadline_at": row.deadline_at,
                }
                for row in running
            ],
            "reaped": reaped,
            "server_time": _now(),
        }
    finally:
        db.close()


@router.post("/claim")
def claim(request: Request, device: DeviceAgent = CurrentDevice):
    """领取一条已排队任务；没有任务时返回 task=null。

    领取前先收掉自己超时的任务，保证队列里不会出现"永远 running"的僵尸任务。
    """
    db = SessionLocal()
    try:
        svc.reap_stale_tasks(db, device_id=device.id)
        task, blocked = svc.claim_next_task(db, device)
        if blocked is not None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "设备令牌无效或已被撤销")
        if task is None:
            return {"task": None}
        log_event(db, "device.task_claimed", request, device.user_id,
                  f"task={task.task_uid} kind={task.kind} attempts={task.attempts}")
        payload = svc.task_out(task)
        db.expunge(task)
        return {"task": payload}
    finally:
        db.close()


@router.post("/tasks/{task_uid}/result")
def submit_result(task_uid: str, payload: DeviceTaskResultIn, request: Request,
                  device: DeviceAgent = CurrentDevice):
    db = SessionLocal()
    try:
        # 行锁 + 事务内复查：并发回执里只有一个能拿到锁并把任务写成终态，其余一律 409；
        # deadline 也在同一事务里判断，过期回执不落库、直接按超时收尾。
        task = db.execute(
            select(DeviceTask).where(DeviceTask.task_uid == task_uid).with_for_update()
        ).scalar_one_or_none()
        if task is None or task.device_id != device.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "任务不存在")
        if task.status != "running":
            raise HTTPException(status.HTTP_409_CONFLICT, f"任务当前状态 {task.status} 不能回传结果")
        now = _now()
        deadline = svc._aware(task.deadline_at)
        if deadline is not None and deadline <= now:
            state = svc.finalize_timeout(task, now)
            db.commit()
            log_event(db, "device.task_result_rejected_late", request, device.user_id,
                      f"task={task.task_uid} state={state} deadline={deadline.isoformat()}")
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "回执已超过截止时间，结果未被接收；任务已按超时规则处理",
            )
        task.status = payload.status
        task.result = (payload.result or "")[: svc.MAX_RESULT_CHARS] or None
        task.error = (payload.error or "")[:2000] or None
        if payload.status == "succeeded":
            # 成功后清掉上一轮重试留下的超时说明，避免用户看到过期告警
            task.error = None
        task.exit_code = payload.exit_code
        task.finished_at = now
        task.deadline_at = None
        db.commit()
        log_event(db, "device.task_result", request, device.user_id,
                  f"task={task.task_uid} status={task.status} exit={task.exit_code}")
        out = svc.task_out(task)
        db.expunge(task)
        return out
    finally:
        db.close()
