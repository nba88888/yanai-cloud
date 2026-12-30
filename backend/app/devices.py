"""设备任务中心的公共逻辑：令牌、配对码、指令类别策略、任务序列化。

设计原则（与 Bucket 的权限分级一致）：
- 只读指令（查询环境、读文件、列目录）直接进队列；
- 写类指令（执行命令、写文件）必须由账号本人在网页上显式审批后才进队列；
- 破坏性指令（删文件、发布）除审批外还要单独确认（confirm=true），不能"顺手点一下"；
- 执行有截止时间：超时未回执的只读任务自动重排队（最多 3 次），写类与破坏性任务绝不自动重试，
  避免同一副作用被执行两次；
- 设备令牌与配对码都只存 SHA-256，明文只在签发那一次出现；
- 设备被撤销后，令牌立即失效，未执行的任务随之取消；
- 命令任务不接受任意命令行：云端只放行 COMMAND_CATALOG 里的命令名 + 参数模式，
  危险命令还要求设备声明 dangerous_command 能力，否则云端直接拒发（设备端仍需再查自己的白名单）。
"""

import hashlib
import json
import re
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
        "risk": "destructive",
        "required": ["path"],
        "desc": "删除一个文件，必须审批并单独确认（不可恢复）",
    },
    "publish": {
        "label": "发布任务",
        "risk": "destructive",
        "required": ["target", "summary"],
        "desc": "把结果发布到指定位置（例如仓库 issue），必须审批",
    },
}

# ---- 命令白名单：命令名 + 参数模式 ----
# 云端只放行这里列出的命令。args_pattern 用整串匹配，禁止管道/重定向/串联等 shell 元字符。
# tier: read（只读，但仍需用户审批）/ dangerous（危险，需设备声明 capability + 单独确认）
COMMAND_CATALOG: dict[str, dict] = {
    "whoami": {"tier": "read", "args_pattern": r"", "desc": "当前登录用户"},
    "hostname": {"tier": "read", "args_pattern": r"", "desc": "主机名"},
    "ver": {"tier": "read", "args_pattern": r"", "desc": "Windows 版本"},
    "systeminfo": {"tier": "read", "args_pattern": r"", "desc": "系统概况"},
    "ipconfig": {"tier": "read", "args_pattern": r"(/all)?", "desc": "网络配置"},
    "tasklist": {"tier": "read", "args_pattern": r"(/fo (table|csv|list))?", "desc": "进程列表"},
    "dir": {
        "tier": "read",
        "args_pattern": r'(("[^"]{1,250}")|([A-Za-z]:\\[^|&;<>^%\r\n]{0,240})|())',
        "desc": "列目录",
    },
    "type": {
        "tier": "read",
        "args_pattern": r'("[^"]{1,250}")|([A-Za-z]:\\[^|&;<>^%\r\n]{0,240})',
        "desc": "查看文本文件",
    },
    "python": {"tier": "read", "args_pattern": r"(--version|-V)", "desc": "Python 版本"},
    # 危险命令：必须在设备 capabilities 里显式声明 dangerous_command，且审批时 confirm=true
    "shutdown": {"tier": "dangerous", "args_pattern": r"(/s)?( ?/t [0-9]{1,5})?", "desc": "关机"},
    "taskkill": {
        "tier": "dangerous",
        "args_pattern": r"(/pid [0-9]{1,6})?( ?/im [A-Za-z0-9_.-]{1,64})?( ?/f)?",
        "desc": "结束进程",
    },
    "net": {"tier": "dangerous", "args_pattern": r"(user|stop|start) [A-Za-z0-9_. -]{1,40}", "desc": "账户/服务"},
    "reg": {"tier": "dangerous", "args_pattern": r"(add|delete|query) [A-Za-z0-9_\\. -]{1,120}", "desc": "注册表"},
    "sc": {"tier": "dangerous", "args_pattern": r"(stop|start|query) [A-Za-z0-9_.-]{1,64}", "desc": "服务控制"},
    "del": {"tier": "dangerous", "args_pattern": r'("[^"]{1,250}")|([A-Za-z]:\\[^|&;<>^%\r\n]{0,240})', "desc": "删除文件"},
    "rmdir": {"tier": "dangerous", "args_pattern": r'("[^"]{1,250}")|([A-Za-z]:\\[^|&;<>^%\r\n]{0,240})', "desc": "删除目录"},
    "format": {"tier": "dangerous", "args_pattern": r"[A-Za-z]:( ?/q)?", "desc": "格式化"},
    "diskpart": {"tier": "dangerous", "args_pattern": r"", "desc": "磁盘分区"},
    "powershell": {"tier": "dangerous", "args_pattern": r"[A-Za-z0-9_.\\: -]{1,160}", "desc": "PowerShell"},
    "cmd": {"tier": "dangerous", "args_pattern": r"[A-Za-z0-9_.\\: -]{1,160}", "desc": "cmd"},
    "wmic": {"tier": "dangerous", "args_pattern": r"[A-Za-z0-9_.\\: -]{1,160}", "desc": "WMI"},
    "schtasks": {"tier": "dangerous", "args_pattern": r"[A-Za-z0-9_.\\: /-]{1,160}", "desc": "计划任务"},
    "bcdedit": {"tier": "dangerous", "args_pattern": r"[A-Za-z0-9_. /-]{1,160}", "desc": "启动配置"},
    "netsh": {"tier": "dangerous", "args_pattern": r"[A-Za-z0-9_. /-]{1,160}", "desc": "网络配置"},
}
DANGEROUS_CAPABILITY = "dangerous_command"
MAX_COMMAND_CHARS = 260
MAX_COMMAND_ARGS = 3

# 通用解释器一律不收录：powershell / cmd / wmic / python / mshta / rundll32 只要允许传脚本，
# 白名单就形同虚设（`powershell -c <任意脚本>` 与直接给 shell 没有区别）。
# 这里只保留命令名、参数个数、参数格式都固定的动作。
_WIN_PATH = r'("[^"]{1,200}"|[A-Za-z]:\\[^"|&;<>^%`$\r\n*?]{0,200})'
_PROTECTED_ROOTS = (
    "c:\\windows",
    "c:\\program files",
    "c:\\program files (x86)",
    "c:\\programdata",
    "c:\\",
)

COMMAND_CATALOG: dict[str, dict] = {
    # ---- 只读：无副作用，但同样必须用户批准后才下发 ----
    "whoami": {"tier": "read", "max_args": 0, "args": r"", "desc": "当前登录用户"},
    "hostname": {"tier": "read", "max_args": 0, "args": r"", "desc": "主机名"},
    "ver": {"tier": "read", "max_args": 0, "args": r"", "desc": "Windows 版本"},
    "systeminfo": {"tier": "read", "max_args": 0, "args": r"", "desc": "系统概况"},
    "ipconfig": {"tier": "read", "max_args": 1, "args": r"(/all)?", "desc": "网络配置（只允许 /all）"},
    "tasklist": {
        "tier": "read",
        "max_args": 2,
        "args": r"(/fo (table|csv|list))?",
        "desc": "进程列表（只允许 /fo table|csv|list）",
    },
    "dir": {"tier": "read", "max_args": 1, "args": _WIN_PATH, "path_args": (0,), "desc": "列目录（单个绝对路径）"},
    "type": {"tier": "read", "max_args": 1, "args": _WIN_PATH, "path_args": (0,), "desc": "查看文本文件（单个绝对路径）"},
    # ---- 危险：设备必须声明 dangerous_command，审批还要 confirm=true，参数逐项受限 ----
    "shutdown": {
        "tier": "dangerous",
        "max_args": 3,
        "args": r"/s( /t [0-9]{1,5})?",
        "desc": "关机（只允许 /s [/t 秒]）",
    },
    "taskkill": {
        "tier": "dangerous",
        "max_args": 3,
        "args": r"(/pid [0-9]{1,7}|/im [A-Za-z0-9_.-]{1,64})( /f)?",
        "desc": "结束进程（只允许 /pid 数字 或 /im 进程名，可加 /f）",
    },
    "sc": {
        "tier": "dangerous",
        "max_args": 2,
        "args": r"(query|start|stop) [A-Za-z0-9_.-]{1,64}",
        "desc": "服务控制（只允许 query/start/stop 单个服务名）",
    },
    "del": {
        "tier": "dangerous",
        "max_args": 1,
        "args": _WIN_PATH,
        "path_args": (0,),
        "protected_guard": True,
        "desc": "删除单个文件（禁通配符、禁系统目录）",
    },
    "rmdir": {
        "tier": "dangerous",
        "max_args": 3,
        "args": _WIN_PATH + r"( /s)?( /q)?",
        "path_args": (0,),
        "protected_guard": True,
        "desc": "删除目录（禁通配符、禁系统目录，可加 /s /q）",
    },
}

# 命令行里一律不允许出现的字符：管道、重定向、串联、变量展开、反引号、命令替换
COMMAND_FORBIDDEN_CHARS = "|&;<>^%`$"


def _split_args(args: str) -> list[str]:
    """按空白切分参数，双引号内的空格不切分。"""
    tokens, buf, quoted = [], [], False
    for ch in args:
        if ch == '"':
            quoted = not quoted
            buf.append(ch)
        elif ch.isspace() and not quoted:
            if buf:
                tokens.append("".join(buf))
                buf = []
        else:
            buf.append(ch)
    if buf:
        tokens.append("".join(buf))
    return tokens


def _check_path_arg(value: str, *, destructive: bool) -> None:
    """路径参数的额外约束：禁穿越、禁通配符、禁 UNC、破坏性命令禁系统目录。"""
    path = value.strip().strip('"')
    if not path:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "路径参数不能为空")
    if "*" in path or "?" in path:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "路径不允许通配符")
    if ".." in path.split("\\"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "路径不允许包含 .. 穿越")
    if path.startswith("\\\\"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "不允许 UNC 网络路径")
    if "/" in path:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "路径请使用 Windows 反斜杠形式")
    if _is_relative_path(path):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "路径必须是盘符绝对路径（如 C:\\tmp\\a.txt）",
        )


def _is_relative_path(path: str) -> bool:
    # 盘符根目录 `C:\` 本身也算绝对路径，交给 protected_guard 单独判
    return re.match(r"^[A-Za-z]:\\", path) is None


def validate_command(raw: str, device_capabilities: list[str] | None = None) -> tuple[str, str]:
    """校验命令名与参数，返回 (risk, 规范化命令)。

    拒绝口径：非白名单命令、参数个数/格式不符、含管道或变量等元字符、
    路径穿越或通配符、破坏性命令指向系统目录、危险命令但设备未声明能力。
    """
    text_value = (raw or "").strip()
    if not text_value:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "缺少必填字段：command")
    if len(text_value) > MAX_COMMAND_CHARS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "命令过长")
    if "\n" in text_value or "\r" in text_value:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "命令不能包含换行")
    hits = sorted({ch for ch in text_value if ch in COMMAND_FORBIDDEN_CHARS})
    if hits:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"命令不允许包含 {' '.join(hits)} 等字符（禁止管道、重定向、串联和变量展开）",
        )
    match = re.fullmatch(r"(\S+)(?:\s+(.*))?", text_value)
    name = match.group(1).lower()
    args = re.sub(r"\s+", " ", (match.group(2) or "").strip())
    spec = COMMAND_CATALOG.get(name)
    if spec is None:
        allowed = "、".join(sorted(COMMAND_CATALOG))
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"命令不在云端白名单内：{name[:32]}；当前只放行 {allowed}（通用解释器如 powershell/cmd/wmic 一律禁止）",
        )
    if not re.fullmatch(spec["args"], args):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"命令参数不符合白名单模式：{name} {args[:80]}",
        )
    tokens = _split_args(args)
    if len(tokens) > spec.get("max_args", MAX_COMMAND_ARGS):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"命令参数过多：{name} 最多 {spec.get('max_args', MAX_COMMAND_ARGS)} 个参数",
        )
    for index in spec.get("path_args", ()):
        if index >= len(tokens):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"{name} 需要一个路径参数")
        _check_path_arg(tokens[index], destructive=bool(spec.get("protected_guard")))
        if spec.get("protected_guard"):
            path_l = tokens[index].strip().strip('"').lower()
            for root in _PROTECTED_ROOTS:
                if len(root) == 3:  # 盘符根目录：只禁止直接作用于整个盘
                    hit = path_l == root
                else:
                    hit = path_l == root or path_l.startswith(root + "\\")
                if hit:
                    raise HTTPException(
                        status.HTTP_422_UNPROCESSABLE_ENTITY,
                        f"{name} 不能作用于系统目录：{tokens[index][:80]}",
                    )
    if spec["tier"] == "dangerous":
        caps = [str(c) for c in (device_capabilities or [])]
        if DANGEROUS_CAPABILITY not in caps:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                f"设备未声明 {DANGEROUS_CAPABILITY} 能力，云端拒绝下发危险命令",
            )
        risk = "destructive"
    else:
        # 命令一律至少需要审批：即使命令本身只读，也不允许未经用户授权就执行
        risk = "write"
    normalized = name if not args else f"{name} {args}"
    return risk, normalized


PAIR_CODE_TTL_MINUTES = 10
APPROVAL_TTL_MINUTES = 30          # 待审批任务超过这个时间自动作废，不能"攒着以后批准"
DEFAULT_TASK_TIMEOUT_S = 120
MIN_TASK_TIMEOUT_S = 5
MAX_TASK_TIMEOUT_S = 900
MAX_READ_ATTEMPTS = 3              # 只读任务超时后最多重排队 3 次（含首跑共 3 次）
PAIR_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 去掉易混的 I/O/0/1
DEVICE_ONLINE_WINDOW_SECONDS = 120
MAX_PAYLOAD_BYTES = 16 * 1024
MAX_RESULT_CHARS = 100_000
RISK_LABELS = {"read": "只读", "write": "写入", "destructive": "破坏性"}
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

def validate_task(
    kind: str,
    payload: dict,
    device_capabilities: list[str] | None = None,
) -> tuple[str, dict]:
    """校验指令类别与 payload，返回 (risk, 规范化后的 payload)。

    kind=command 时不接受任意命令行：只按 COMMAND_CATALOG 放行命令名与参数模式，
    危险命令还要求设备声明 dangerous_command 能力。
    """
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
    risk = spec["risk"]
    if kind == "command":
        risk, normalized = validate_command(cleaned["command"], device_capabilities)
        cleaned["command"] = normalized
        cleaned["command_name"] = normalized.split(" ", 1)[0]
    # 只保留白名单字段与少量通用字段，其余一律丢弃，避免夹带未知指令
    if isinstance(payload.get("timeout_s"), (int, str)) and not isinstance(payload.get("timeout_s"), bool):
        try:
            timeout_s = int(str(payload["timeout_s"]).strip())
        except (TypeError, ValueError):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "timeout_s 必须是整数秒")
        cleaned["timeout_s"] = max(MIN_TASK_TIMEOUT_S, min(MAX_TASK_TIMEOUT_S, timeout_s))
    if isinstance(payload.get("note"), str):
        cleaned["note"] = payload["note"][:255]
    raw = json.dumps(cleaned, ensure_ascii=False)
    if len(raw.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "payload 过大")
    return risk, cleaned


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
        "risk_label": RISK_LABELS.get(task.risk, task.risk),
        "status": task.status,
        "status_label": STATUS_LABELS.get(task.status, task.status),
        "needs_approval": task.status == "pending_approval",
        "result": task.result,
        "error": task.error,
        "exit_code": task.exit_code,
        "approval_note": task.approval_note,
        "attempts": task.attempts or 0,
        "deadline_at": task.deadline_at,
        "approval_expires_at": approval_deadline(task),
        "created_at": task.created_at,
        "approved_at": task.approved_at,
        "started_at": task.started_at,
        "finished_at": task.finished_at,
    }


# ---------------- 时间与超时 ----------------

def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def approval_deadline(task: DeviceTask) -> datetime | None:
    """待审批任务的有效期：只有 pending_approval 才有意义。"""
    if task.status != "pending_approval":
        return None
    created = _aware(task.created_at)
    return None if created is None else created + timedelta(minutes=APPROVAL_TTL_MINUTES)


def approval_expired(task: DeviceTask) -> bool:
    deadline = approval_deadline(task)
    return deadline is not None and deadline <= datetime.now(timezone.utc)


def task_timeout_s(task: DeviceTask) -> int:
    payload = task_payload_dict(task)
    raw = payload.get("timeout_s")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = DEFAULT_TASK_TIMEOUT_S
    return max(MIN_TASK_TIMEOUT_S, min(MAX_TASK_TIMEOUT_S, value))


def finalize_timeout(task: DeviceTask, now: datetime | None = None) -> str:
    """把一条超时任务按规则收尾：只读且没超次数 → 重排队；否则失败。返回收尾后的状态。"""
    now = now or datetime.now(timezone.utc)
    attempts = task.attempts or 0
    if task.risk == "read" and attempts < MAX_READ_ATTEMPTS:
        task.status = "queued"
        task.queued_at = now
        task.started_at = None
        task.deadline_at = None
        task.error = f"第 {attempts} 次执行超时（{task_timeout_s(task)} 秒无回执），已重新排队"
        return task.status
    task.status = "failed"
    task.finished_at = now
    task.deadline_at = None
    task.error = (
        f"执行超时：{task_timeout_s(task)} 秒内没有收到设备回执"
        if task.risk == "read"
        else f"执行超时：{task_timeout_s(task)} 秒内没有收到设备回执；写类任务不会自动重试，请先确认设备端状态再重新发起"
    )
    return task.status


def locked_device(db: Session, device_id: int) -> DeviceAgent | None:
    """在当前事务里锁住设备行，作为"领取 / 审批 / 撤销"的串行化点。"""
    return db.execute(
        select(DeviceAgent).where(DeviceAgent.id == device_id).with_for_update()
    ).scalar_one_or_none()


def _expire_stale_approvals(db: Session, user_id: int | None = None) -> int:
    """待审批超时的任务直接作废，不给"过几天再点批准"留窗口。"""
    stmt = select(DeviceTask).where(DeviceTask.status == "pending_approval")
    if user_id is not None:
        stmt = stmt.where(DeviceTask.user_id == user_id)
    rows = db.execute(stmt).scalars().all()
    expired = [row for row in rows if approval_expired(row)]
    for row in expired:
        row.status = "canceled"
        row.error = f"审批超过 {APPROVAL_TTL_MINUTES} 分钟未处理，任务已自动作废"
        row.finished_at = datetime.now(timezone.utc)
    if expired:
        db.commit()
    return len(expired)


def reap_stale_tasks(db: Session, *, device_id: int | None = None, user_id: int | None = None) -> dict:
    """把超时未回执的任务收掉。

    - 只读任务：还没超过重试上限就重新排队（设备重连后能再领到），超过则判失败；
    - 写类/破坏性任务：一律判失败、不自动重试，避免同一条命令被执行两次；
    - 同时把过期的"待审批"任务作废。
    """
    _expire_stale_approvals(db, user_id)
    stmt = select(DeviceTask).where(DeviceTask.status == "running")
    if device_id is not None:
        stmt = stmt.where(DeviceTask.device_id == device_id)
    if user_id is not None:
        stmt = stmt.where(DeviceTask.user_id == user_id)
    now = datetime.now(timezone.utc)
    requeued = failed = 0
    for task in db.execute(stmt).scalars().all():
        deadline = _aware(task.deadline_at)
        if deadline is None:
            started = _aware(task.started_at) or _aware(task.created_at) or now
            deadline = started + timedelta(seconds=task_timeout_s(task))
        if deadline > now:
            continue
        state = finalize_timeout(task, now)
        if state == "queued":
            requeued += 1
        else:
            failed += 1
    if requeued or failed:
        db.commit()
    return {"requeued": requeued, "failed": failed}


# ---------------- 队列操作 ----------------

def claim_next_task(db: Session, device: DeviceAgent) -> tuple[DeviceTask | None, str | None]:
    """设备端领取一条已排队任务。

    返回 (task, 拒绝原因)。为了和"撤销设备"打成串行：
    先锁设备行并复查 revoked_at，再锁任务行；撤销先拿到锁时这里直接拒绝，不会再领到任务。
    """
    locked = locked_device(db, device.id)
    if locked is None or locked.revoked_at is not None:
        db.commit()
        return None, "设备已撤销" if locked is not None else "设备不存在"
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
        return None, None
    task = db.execute(
        select(DeviceTask).where(DeviceTask.task_uid == uid).with_for_update()
    ).scalar_one()
    if task.status != "queued":
        db.commit()
        return None, None
    started = datetime.now(timezone.utc)
    task.status = "running"
    task.started_at = started
    task.attempts = (task.attempts or 0) + 1
    task.deadline_at = started + timedelta(seconds=task_timeout_s(task))
    db.commit()
    db.refresh(task)
    return task, None


def cancel_queued_for_device(db: Session, device_id: int, reason: str) -> int:
    """设备撤销时，把还没执行的任务统一取消。"""
    rows = db.execute(
        select(DeviceTask)
        .where(
            DeviceTask.device_id == device_id,
            DeviceTask.status.in_(("pending_approval", "queued", "running")),
        )
        .with_for_update()
    ).scalars().all()
    for row in rows:
        row.status = "canceled"
        row.error = reason
        row.finished_at = datetime.now(timezone.utc)
        row.deadline_at = None
    db.commit()
    return len(rows)
