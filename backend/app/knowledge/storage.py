"""知识库文件落盘：随机文件名 + 用户目录隔离 + 路径穿越防护。"""

import hashlib
import os
import re
import shutil
import uuid
from pathlib import Path

from app.knowledge.extract import MAX_FILE_BYTES

# 默认落在 backend/storage/knowledge；测试用 KNOWLEDGE_STORAGE_ROOT 指到临时目录，避免污染真实目录
ROOT = Path(
    os.environ.get("KNOWLEDGE_STORAGE_ROOT")
    or (Path(__file__).resolve().parent.parent.parent / "storage" / "knowledge")
)

_BAD_CHARS = re.compile(r'[\x00-\x1f<>:"/\\|?*]')


class StorageError(Exception):
    pass


def ensure_root() -> None:
    ROOT.mkdir(parents=True, exist_ok=True)


def safe_filename(name: str) -> str:
    """只保留文件名本身，去掉路径、控制字符与超长部分。"""
    base = re.split(r"[\\/]", name or "")[-1]
    base = _BAD_CHARS.sub("_", base).strip(" .")
    if not base or base in {".", ".."}:
        base = "未命名文件"
    return base[:180]


def user_dir(user_id: int) -> Path:
    d = ROOT / str(int(user_id))
    d.mkdir(parents=True, exist_ok=True)
    return d


def save(user_id: int, filename: str, data: bytes) -> tuple[str, str]:
    """返回 (磁盘文件名, sha256)。用户目录从数据库里的 user_id 生成，不接受任何外部路径。"""
    if len(data) == 0:
        raise StorageError("文件是空的")
    if len(data) > MAX_FILE_BYTES:
        raise StorageError(f"文件超过大小上限（{MAX_FILE_BYTES // (1024 * 1024)}MB）")
    ensure_root()
    ext = Path(filename).suffix.lower()
    stored = f"{uuid.uuid4().hex}{ext}"
    target = user_dir(user_id) / stored
    target.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    return stored, digest


def resolve(user_id: int, stored_name: str) -> Path:
    """只允许访问自己目录下的随机文件名，任何 .. 或绝对路径都会被拒绝。"""
    if not re.fullmatch(r"[0-9a-f]{32}\.[a-z0-9]{2,6}", stored_name or ""):
        raise StorageError("非法的文件标识")
    base = (ROOT / str(int(user_id))).resolve()
    path = (base / stored_name).resolve()
    if base not in path.parents:
        raise StorageError("路径越界")
    return path


def remove(user_id: int, stored_name: str) -> None:
    try:
        resolve(user_id, stored_name).unlink(missing_ok=True)
    except StorageError:
        pass


def remove_user_dir(user_id: int) -> None:
    d = ROOT / str(int(user_id))
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
