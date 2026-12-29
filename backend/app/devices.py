"""设备任务中心的公共逻辑：令牌、配对码、指令类别策略、任务序列化。

设计原则（与 Bucket 的权限分级一致）：
- 只读指令（查询环境、读文件、列目录）直接进队列；
- 写类指令（执行命令、写文件、删文件、发布）必须由账号本人在网页上显式审批后才进队列；
- 设备令牌与配对码都只存 SHA-256，明文只在签发那一次出现；
- 设备被撤销后，令牌立即失效，未执行的任务随之取消。
"""

import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import DeviceAgent, DeviceTask

# ---- 指令类别：risk 决定是否需要审批，required 决定 payload 必填字段 ----
TASK_KINDS: dict[str, dict] = {
    "env": {
        "label": "查询环境",
        "risk": "read",
        "required": [],
        "desc": "读取设备的主机名、系统版本、Python 版本、磁盘与内存概况",
    },
    "read_file": {
        "label": "读取文件",
        "risk": "read",
        "required": ["path"],
        "desc": "读取一个文本文件的内容（单次上限 64KB，超出截断）",
    },
    "list_dir": {
        "label": "列目录",
        "risk": "read",
        "required": ["path"],
        "desc": "列出目录下的文件名与大小，最多 200 条",
    },
    "command": {
        "label": "执行命令",
        "risk": "write",
        "required": ["command"],
        "desc": "在设备上执行一条命令，必须审批；设备端只会执行白名单内的只读工具",
    },
    "write_file": {
        "label": "写入文件",
        "risk": "write",
        "required": ["path", "content"],
        "desc": "写入一个文本文件，必须审批",
    },
    "delete_file": {
        "label": "删除文件",
        "risk": "write",
        "required": ["path"],
        "desc": "删除一个文件，必须审批",
    },
    "publish": {
        "label": "发布任务",
        "risk": "write",
        "required": ["target", "summary"],
        "desc": "把结果发布到指定位置（例如仓库 issue），必须审批",
    },
}

PAIR_CODE_TTL_MINUTES = 10
PAIR_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 去掉易混的 I/O/0/1
DEVICE_ONLINE_WINDOW_SECONDS = 120
MAX_PAYLOAD_BYTES = 16 * 1024
MAX_RESULT_CHARS = 100_000
AGENT_TOKEN_PREFIX = "yand_"

STATUS_LABELS = {
    "pending_approval": "待审批",
    "queued": "已排队",
    "running": "执行中",
    "succeeded": "已完成",
    "failed": "失败",
    "canceled": "已取消",
    "rejected": "已拒绝",
}


# ---------------- 令牌与配对码 ----------------

def new_agent_token() -> str:
    return AGENT_TOKEN_PREFIX + secrets.token_hex(24)


def hash_secret(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def new_pair_code() -> str:
    body = "".join(secrets.choice(PAIR_CODE_ALPHABET) for _ in range(8))
    return f"{body[:4]}-{body[4:]}"


def normalize_pair_code(raw: str) -> str:
    return "".join(ch for ch in (raw or "").upper() if ch.isalnum())


def pair_code_expires() -> datetime:
    return datetime.now(timezone.utc) + timedelta(minutes=PAIR_CODE_TTL_MINUTES)


def pair_fingerprint(code: str) -> str:
    """给前端/日志用的短指纹，不泄露完整配对码。"""
    return hash_secret(normalize_pair_code(code))[:8]


# ---------------- 指令校验 ----------------

def validate_task(kind: str, payload: dict) -> tuple[str, dict]:
    """校验指令类别与 payload，返回 (risk, 规范化后的 payload)。"""
    spec = TASK_KINDS.get(kind)
    if spec is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"未知指令类别：{kind}")
    if not isinstance(payload, dict):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "payload 必须是对象")
    cleaned: dict = {}
    for field in spec["required"]:
        value = payload.get(field)
        if not isinstance(value, str) or not value.strip():
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"缺少必填字段：{field}")
        cleaned[field] = value.strip()
    # 只保留白名单字段与少量通用字段，其余一律丢弃，避免夹带未知指令
    for extra in ("timeout_s", "note"):
        if extra in payload and isinstance(payload[extra], (int, str)):
            cleaned[extra] = payload[extra]
    raw = json.dumps(cleaned, ensure_ascii=False)
    if len(raw.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "payload 过大")
    return spec["risk"], cleaned


def task_payload_dict(task: DeviceTask) -> dict:
    try:
        return json.loads(task.payload or "{}")
    except json.JSONDecodeError:
        return {}


# ---------------- 序列化 ----------------

def device_online(device: DeviceAgent) -> bool:
    if device.revoked_at is not None or device.last_seen_at is None:
        return False
    seen = device.last_seen_at
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - seen).total_seconds() <= DEVICE_ONLINE_WINDOW_SECONDS


def device_out(device: DeviceAgent, pending: int = 0) -> dict:
    try:
        caps = json.loads(device.capabilities or "[]")
    except json.JSONDecodeError:
        caps = []
    return {
        "id": device.id,
        "name": device.name,
        "platform": device.platform,
        "agent_version": device.agent_version,
        "capabilities": caps,
        "online": device_online(device),
        "revoked": device.revoked_at is not None,
        "last_seen_at": device.last_seen_at,
        "created_at": device.created_at,
        "pending_approval": pending,
    }


def task_out(task: DeviceTask) -> dict:
    return {
        "task_uid": task.task_uid,
        "device_id": task.device_id,
        "kind": task.kind,
        "kind_label": TASK_KINDS.get(task.kind, {}).get("label", task.kind),
        "title": task.title,
        "payload": task_payload_dict(task),
        "risk": task.risk,
        "status": task.status,
        "status_label": STATUS_LABELS.get(task.status, task.status),
        "needs_approval": task.status == "pending_approval",
        "result": task.result,
        "error": task.error,
        "exit_code": task.exit_code,
        "approval_note": task.approval_note,
        "created_at": task.created_at,
        "approved_at": task.approved_at,
        "started_at": task.started_at,
        "finished_at": task.finished_at,
    }


# ---------------- 队列操作 ----------------

def claim_next_task(db: Session, device: DeviceAgent) -> DeviceTask | None:
    """设备端领取一条已排队任务；用 SKIP LOCKED 保证同一任务只会被领一次。"""
    uid = db.execute(
        text(
            "SELECT task_uid FROM device_tasks "
            "WHERE device_id = :device_id AND status = 'queued' "
            "ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED"
        ),
        {"device_id": device.id},
    ).scalar()
    if not uid:
        db.commit()
        return None
    task = db.execute(select(DeviceTask).where(DeviceTask.task_uid == uid)).scalar_one()
    task.status = "running"
    task.started_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(task)
    return task


def cancel_queued_for_device(db: Session, device_id: int, reason: str) -> int:
    """设备撤销时，把还没执行的任务统一取消。"""
    rows = db.execute(
        select(DeviceTask).where(
            DeviceTask.device_id == device_id,
            DeviceTask.status.in_(("pending_approval", "queued")),
        )
    ).scalars().all()
    for row in rows:
        row.status = "canceled"
        row.error = reason
        row.finished_at = datetime.now(timezone.utc)
    db.commit()
    return len(rows)
