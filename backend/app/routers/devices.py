"""用户侧的设备与任务接口：配对码、设备管理、下发指令、审批、取消。

写类指令（command / write_file / delete_file / publish）不会直接下发，
而是先停在 pending_approval，必须由账号本人在网页上点"批准"才进队列。
"""

import json
import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Request, status
from sqlalchemy import func, select

from app import devices as svc
from app.deps import CurrentUser, DbSession
from app.models import DeviceAgent, DevicePairCode, DeviceTask
from app.schemas import DeviceApproveIn, DeviceTaskIn
from app.sessions import log_event

router = APIRouter(prefix="/api/v1/devices", tags=["devices"])

MAX_TASK_TITLE = 200


def _own_device(db: DbSession, user_id: int, device_id: int) -> DeviceAgent:
    device = db.get(DeviceAgent, device_id)
    if device is None or device.user_id != user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "设备不存在")
    return device


def _own_task(db: DbSession, user_id: int, task_uid: str) -> DeviceTask:
    task = db.execute(select(DeviceTask).where(DeviceTask.task_uid == task_uid)).scalar_one_or_none()
    if task is None or task.user_id != user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "任务不存在")
    return task


def _pending_count(db: DbSession, user_id: int, device_id: int) -> int:
    return int(
        db.execute(
            select(func.count())
            .select_from(DeviceTask)
            .where(
                DeviceTask.user_id == user_id,
                DeviceTask.device_id == device_id,
                DeviceTask.status == "pending_approval",
            )
        ).scalar_one()
    )


@router.get("")
def list_devices(db: DbSession, user: CurrentUser):
    reaped = svc.reap_stale_tasks(db, user_id=user.id)
    rows = db.execute(
        select(DeviceAgent).where(DeviceAgent.user_id == user.id).order_by(DeviceAgent.created_at.desc())
    ).scalars().all()
    return {
        "devices": [svc.device_out(row, _pending_count(db, user.id, row.id)) for row in rows],
        "kinds": [
            {
                "kind": kind,
                "label": spec["label"],
                "risk": spec["risk"],
                "risk_label": svc.RISK_LABELS.get(spec["risk"], spec["risk"]),
                "required": spec["required"],
                "desc": spec["desc"],
                "needs_approval": spec["risk"] != "read",
                "needs_confirm": spec["risk"] == "destructive",
            }
            for kind, spec in svc.TASK_KINDS.items()
        ],
        "online_window_s": svc.DEVICE_ONLINE_WINDOW_SECONDS,
        "risk_labels": svc.RISK_LABELS,
        "approval_ttl_minutes": svc.APPROVAL_TTL_MINUTES,
        "max_read_attempts": svc.MAX_READ_ATTEMPTS,
        "reaped": reaped,
        "pair_code_ttl_minutes": svc.PAIR_CODE_TTL_MINUTES,
        # 执行器状态如实返回：云端协议只是"协议已完成"，真正的执行要靠设备端程序
        "executor": {
            "cloud_protocol": "ready",
            "windows_bridge": "not_implemented",
            "can_control_computer": False,
            "explain": "云端只负责配对、排队、审批与回执；Windows Bridge 设备端程序尚未接入，"
                       "因此现在还不能远程控制电脑。设备显示在线只代表它在按协议发心跳。",
        },
        "command_policy": {
            "max_chars": svc.MAX_COMMAND_CHARS,
            "dangerous_capability": svc.DANGEROUS_CAPABILITY,
            "catalog": {
                name: {"tier": spec["tier"], "max_args": spec.get("max_args", svc.MAX_COMMAND_ARGS),
                       "desc": spec["desc"]}
                for name, spec in svc.COMMAND_CATALOG.items()
            },
            "forbidden_chars": svc.COMMAND_FORBIDDEN_CHARS,
            "note": "通用解释器（powershell/cmd/wmic/python 等）不在白名单，云端不接受任意脚本；"
                    "白名单内的命令也必须用户批准，危险命令还要设备声明 dangerous_command 且审批 confirm=true",
        },
        "note": "未配对任何设备时这里不会显示已连接状态，也不会出现假的任务记录",
    }


@router.get("/tasks")
def list_tasks(
    db: DbSession,
    user: CurrentUser,
    device_id: int | None = Query(default=None),
    task_status: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=30, ge=1, le=100),
):
    svc.reap_stale_tasks(db, user_id=user.id)
    stmt = select(DeviceTask).where(DeviceTask.user_id == user.id)
    if device_id is not None:
        stmt = stmt.where(DeviceTask.device_id == device_id)
    if task_status:
        stmt = stmt.where(DeviceTask.status == task_status)
    rows = db.execute(stmt.order_by(DeviceTask.created_at.desc()).limit(limit)).scalars().all()
    return {
        "tasks": [svc.task_out(row) for row in rows],
        "statuses": svc.STATUS_LABELS,
    }


@router.get("/tasks/{task_uid}")
def task_detail(task_uid: str, db: DbSession, user: CurrentUser):
    svc.reap_stale_tasks(db, user_id=user.id)
    db.expire_all()
    return svc.task_out(_own_task(db, user.id, task_uid))


@router.post("/pair-code")
def create_pair_code(db: DbSession, user: CurrentUser, request: Request):
    code = svc.new_pair_code()
    row = DevicePairCode(
        user_id=user.id,
        code_hash=svc.hash_secret(svc.normalize_pair_code(code)),
        expires_at=svc.pair_code_expires(),
    )
    db.add(row)
    db.commit()
    log_event(db, "device.pair_code_issued", request, user.id, f"fingerprint={svc.pair_fingerprint(code)}")
    return {
        "code": code,
        "expires_at": row.expires_at,
        "ttl_minutes": svc.PAIR_CODE_TTL_MINUTES,
        "note": "配对码 10 分钟内有效且只能用一次；设备端用它换取自己的设备令牌，平台不保存配对码明文",
    }


@router.delete("/{device_id}")
def revoke_device(device_id: int, db: DbSession, user: CurrentUser, request: Request):
    device = _own_device(db, user.id, device_id)
    locked = svc.locked_device(db, device.id)
    if locked is None or locked.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "设备不存在")
    device = locked
    if device.revoked_at is None:
        device.revoked_at = datetime.now(timezone.utc)
        db.commit()
        canceled = svc.cancel_queued_for_device(db, device.id, "设备已撤销，未执行的任务被取消")
        log_event(db, "device.revoked", request, user.id, f"device={device.id} canceled_tasks={canceled}")
    return {"device_id": device.id, "revoked": True}


@router.post("/{device_id}/tasks", status_code=status.HTTP_201_CREATED)
def create_task(device_id: int, payload: DeviceTaskIn, db: DbSession, user: CurrentUser, request: Request):
    _own_device(db, user.id, device_id)
    # 锁设备行：与"撤销设备"串行，撤销提交后不会再冒出新的排队任务
    device = svc.locked_device(db, device_id)
    if device is None or device.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "设备不存在")
    if device.revoked_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "设备已撤销，不能再下发指令")
    try:
        caps = json.loads(device.capabilities or "[]")
    except json.JSONDecodeError:
        caps = []
    risk, cleaned = svc.validate_task(payload.kind, payload.payload, caps)
    now = datetime.now(timezone.utc)
    task = DeviceTask(
        task_uid="dt-" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S") + "-" + secrets.token_hex(4),
        user_id=user.id,
        device_id=device.id,
        kind=payload.kind,
        title=(payload.title or svc.TASK_KINDS[payload.kind]["label"])[:MAX_TASK_TITLE],
        payload=json.dumps(cleaned, ensure_ascii=False),
        risk=risk,
        status="pending_approval" if risk != "read" else "queued",
        queued_at=None if risk != "read" else now,
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    log_event(
        db,
        "device.task_created",
        request,
        user.id,
        f"task={task.task_uid} kind={task.kind} risk={task.risk} status={task.status}",
    )
    return svc.task_out(task)


@router.post("/tasks/{task_uid}/approve")
def approve_task(task_uid: str, payload: DeviceApproveIn, db: DbSession, user: CurrentUser, request: Request):
    task = _own_task(db, user.id, task_uid)
    # 加锁顺序统一为"设备 → 任务"（与领取、撤销一致），避免和撤销互相等待造成死锁
    device = svc.locked_device(db, task.device_id)
    task = db.execute(
        select(DeviceTask).where(DeviceTask.task_uid == task_uid).with_for_update()
    ).scalar_one()
    if task.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "任务不存在")
    if task.status != "pending_approval":
        raise HTTPException(status.HTTP_409_CONFLICT, f"当前状态 {task.status} 不需要审批")
    if svc.approval_expired(task):
        task.status = "canceled"
        task.error = f"审批超过 {svc.APPROVAL_TTL_MINUTES} 分钟未处理，任务已自动作废"
        task.finished_at = datetime.now(timezone.utc)
        db.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, "审批已过期，请重新发起这条指令")
    if device is None or device.revoked_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "设备已撤销，这条指令不能再批准")
    if task.risk == "destructive" and not payload.confirm:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "破坏性指令需要单独确认：请带上 confirm=true 再批准",
        )
    now = datetime.now(timezone.utc)
    task.status = "queued"
    task.approved_at = now
    task.queued_at = now
    task.approval_note = (payload.note or "")[:255] or None
    db.commit()
    db.refresh(task)
    log_event(db, "device.task_approved", request, user.id,
              f"task={task.task_uid} risk={task.risk} confirm={bool(payload.confirm)}")
    return svc.task_out(task)


@router.post("/tasks/{task_uid}/reject")
def reject_task(task_uid: str, payload: DeviceApproveIn, db: DbSession, user: CurrentUser, request: Request):
    task = db.execute(
        select(DeviceTask).where(DeviceTask.task_uid == task_uid).with_for_update()
    ).scalar_one_or_none()
    if task is None or task.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "任务不存在")
    if task.status != "pending_approval":
        raise HTTPException(status.HTTP_409_CONFLICT, f"当前状态 {task.status} 不需要审批")
    task.status = "rejected"
    task.finished_at = datetime.now(timezone.utc)
    task.approval_note = (payload.note or "")[:255] or None
    db.commit()
    db.refresh(task)
    log_event(db, "device.task_rejected", request, user.id, f"task={task.task_uid}")
    return svc.task_out(task)


@router.post("/tasks/{task_uid}/cancel")
def cancel_task(task_uid: str, db: DbSession, user: CurrentUser, request: Request):
    task = db.execute(
        select(DeviceTask).where(DeviceTask.task_uid == task_uid).with_for_update()
    ).scalar_one_or_none()
    if task is None or task.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "任务不存在")
    if task.status not in ("pending_approval", "queued"):
        raise HTTPException(status.HTTP_409_CONFLICT, f"当前状态 {task.status} 不能取消")
    task.status = "canceled"
    task.finished_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(task)
    log_event(db, "device.task_canceled", request, user.id, f"task={task.task_uid}")
    return svc.task_out(task)
