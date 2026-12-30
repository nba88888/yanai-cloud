"""界面偏好：主题 / 壁纸 / 背景参数，按账号存在服务端，跨设备一致。"""

import os
import re
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.dialects.postgresql import insert as pg_insert
from starlette.concurrency import run_in_threadpool

from app.deps import CurrentUser, DbSession
from app.models import UserPreference
from app.schemas import PreferenceIn

router = APIRouter(prefix="/api/v1/preferences", tags=["preferences"])

THEMES = {"deep-space", "glass", "future-blue", "silver"}
WALLPAPERS = {"nebula", "aurora", "grid", "none", "custom"}
# 默认落在 backend/storage/wallpapers；测试用 WALLPAPER_STORAGE_ROOT 指到临时目录
WALLPAPER_DIR = Path(
    os.environ.get("WALLPAPER_STORAGE_ROOT")
    or (Path(__file__).resolve().parent.parent.parent / "storage" / "wallpapers")
)
MAX_WALLPAPER_BYTES = 8 * 1024 * 1024
ALLOWED_WALLPAPER_EXT = {".jpg", ".jpeg", ".png", ".webp"}


def _out(row: UserPreference) -> dict:
    return {
        "theme": row.theme,
        "wallpaper": row.wallpaper,
        "has_custom_wallpaper": bool(row.custom_wallpaper),
        "brightness": row.brightness,
        "blur": row.blur,
        "transparency": row.transparency,
        "sidebar_collapsed": row.sidebar_collapsed,
        "updated_at": row.updated_at,
        "themes": [
            {"id": "deep-space", "label": "深空科技", "tone": "dark"},
            {"id": "glass", "label": "高级玻璃质感", "tone": "dark"},
            {"id": "future-blue", "label": "未来蓝", "tone": "dark"},
            {"id": "silver", "label": "简约银白", "tone": "light"},
        ],
        "wallpapers": [
            {"id": "nebula", "label": "星云深空"},
            {"id": "aurora", "label": "极光弧线"},
            {"id": "grid", "label": "网格地平线"},
            {"id": "none", "label": "纯色"},
        ],
    }


def _row(db: DbSession, user_id: int) -> UserPreference:
    """取（必要时创建）这个账号的偏好行。

    并发首次访问（多标签页 / 多设备同时打开）会同时走创建分支，
    这里用 INSERT ... ON CONFLICT DO NOTHING 保证只有一行、且不会抛主键冲突 500。
    """
    row = db.get(UserPreference, user_id)
    if row is None:
        db.execute(
            pg_insert(UserPreference.__table__)
            .values(user_id=user_id)
            .on_conflict_do_nothing(index_elements=["user_id"])
        )
        db.commit()
        row = db.get(UserPreference, user_id)
        if row is None:  # 理论上不会发生：冲突时说明别人已插入
            raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "界面偏好初始化失败，请重试")
        db.refresh(row)
    return row


def _wallpaper_path(user_id: int, stored: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}\.(?:jpg|jpeg|png|webp)", stored or ""):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "壁纸不存在")
    base = (WALLPAPER_DIR / str(int(user_id))).resolve()
    path = (base / stored).resolve()
    if base not in path.parents:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "壁纸不存在")
    return path


@router.get("")
def get_preferences(db: DbSession, user: CurrentUser):
    return _out(_row(db, user.id))


@router.put("")
def update_preferences(payload: PreferenceIn, db: DbSession, user: CurrentUser):
    row = _row(db, user.id)
    if payload.theme is not None:
        if payload.theme not in THEMES:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "未知主题")
        row.theme = payload.theme
    if payload.wallpaper is not None:
        if payload.wallpaper not in WALLPAPERS:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "未知壁纸")
        if payload.wallpaper == "custom" and not row.custom_wallpaper:
            raise HTTPException(status.HTTP_409_CONFLICT, "还没有上传自定义壁纸")
        row.wallpaper = payload.wallpaper
    if payload.brightness is not None:
        row.brightness = max(60, min(130, payload.brightness))
    if payload.blur is not None:
        row.blur = max(0, min(30, payload.blur))
    if payload.transparency is not None:
        row.transparency = max(0, min(90, payload.transparency))
    if payload.sidebar_collapsed is not None:
        row.sidebar_collapsed = payload.sidebar_collapsed
    db.commit()
    db.refresh(row)
    return _out(row)


@router.post("/wallpaper", status_code=status.HTTP_201_CREATED)
async def upload_wallpaper(db: DbSession, user: CurrentUser, file: UploadFile = File(...)):
    name = (file.filename or "").split("/")[-1].split("\\")[-1]
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED_WALLPAPER_EXT:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "壁纸仅支持 JPG / PNG / WEBP")
    data = await file.read(MAX_WALLPAPER_BYTES + 1)
    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "文件是空的")
    if len(data) > MAX_WALLPAPER_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "壁纸不能超过 8MB")
    head = data[:16]
    ok = (
        (ext in (".jpg", ".jpeg") and head.startswith(b"\xff\xd8\xff"))
        or (ext == ".png" and head.startswith(b"\x89PNG\r\n\x1a\n"))
        or (ext == ".webp" and head[:4] == b"RIFF" and head[8:12] == b"WEBP")
    )
    if not ok:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "文件内容与图片格式不符，拒绝上传")

    def _write() -> str:
        import uuid

        d = WALLPAPER_DIR / str(int(user.id))
        d.mkdir(parents=True, exist_ok=True)
        stored = f"{uuid.uuid4().hex}{ext}"
        (d / stored).write_bytes(data)
        return stored

    stored = await run_in_threadpool(_write)
    row = _row(db, user.id)
    old = row.custom_wallpaper
    row.custom_wallpaper = stored
    row.wallpaper = "custom"
    db.commit()
    db.refresh(row)
    if old:
        try:
            _wallpaper_path(user.id, old).unlink(missing_ok=True)
        except (HTTPException, OSError):
            # 旧文件删不掉不影响新壁纸可用；数据库里已经指向新文件，不会串号
            pass
    return _out(row)


@router.get("/wallpaper")
def get_wallpaper(db: DbSession, user: CurrentUser):
    row = _row(db, user.id)
    if not row.custom_wallpaper:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "还没有自定义壁纸")
    path = _wallpaper_path(user.id, row.custom_wallpaper)
    if not path.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "壁纸文件不存在")
    media = "image/png" if path.suffix == ".png" else "image/webp" if path.suffix == ".webp" else "image/jpeg"
    return FileResponse(path, media_type=media, headers={"Cache-Control": "private, max-age=60"})


@router.delete("/wallpaper")
def delete_wallpaper(db: DbSession, user: CurrentUser):
    row = _row(db, user.id)
    old = row.custom_wallpaper
    row.custom_wallpaper = None
    if row.wallpaper == "custom":
        row.wallpaper = "nebula"
    db.commit()
    if old:
        try:
            _wallpaper_path(user.id, old).unlink(missing_ok=True)
        except HTTPException:
            pass
    db.refresh(row)
    return _out(row)
