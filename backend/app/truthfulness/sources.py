"""来源登记与过期计算（§4.1 / §5）。

单一入口：
    owner_key_for(user_id)             —— 非空 owner_key（"u:<id>" / "public"）
    normalize_url / url_sha256          —— URL 归一化后取 SHA-256
    resolve_expiry(...)                 —— 全仓唯一的过期计算函数
    validate_source_payload / create_source / update_source —— 写库前校验（服务层）

安全边界（§4.1 / §4.6）：
    - public 行任何用户不可写；`identity_verified` 没有核验流程，服务层直接拒绝写入。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import KnowledgeFile, Source
from app.truthfulness.policy import (
    SOURCE_KINDS,
    SOURCE_STATUSES,
    TIMELINESS_SENSITIVE_KINDS,
    TRUST_LEVEL_MAX,
    TRUST_LEVEL_MIN,
)

PUBLIC_OWNER_KEY = "public"
TRACKING_PARAM_PREFIXES = ("utm_",)
TRACKING_PARAMS = frozenset(
    {
        "gclid",
        "fbclid",
        "spm",
        "from",
        "share_source",
        "share_medium",
        "ref",
        "ref_src",
    }
)


class SourceValidationError(ValueError):
    """来源写入校验失败（API 层转 400）。"""


class SourceForbiddenError(PermissionError):
    """越权写 public 行 / 伪造核验状态（API 层转 403）。"""


def owner_key_for(user_id: int | None) -> str:
    """个人来源 `u:<id>`，公共来源 `public`。用非空 owner_key 才能各自去重。"""
    if user_id is None:
        return PUBLIC_OWNER_KEY
    if user_id <= 0:
        raise SourceValidationError("user_id 非法")
    return f"u:{user_id}"


def normalize_url(url: str) -> str:
    """去 utm_*/常见追踪参数、去尾部斜杠、host 小写、丢弃 fragment。"""
    raw = url.strip()
    if not raw:
        raise SourceValidationError("url 不能为空")
    parts = urlsplit(raw)
    if parts.scheme.lower() not in {"http", "https"}:
        raise SourceValidationError("只支持 http/https 链接")
    if not parts.netloc:
        raise SourceValidationError("链接缺少主机名")

    netloc = parts.netloc.lower()
    path = re.sub(r"/+$", "", parts.path) or ""
    query_pairs = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key not in TRACKING_PARAMS and not key.startswith(TRACKING_PARAM_PREFIXES)
    ]
    query = urlencode(sorted(query_pairs))
    return urlunsplit((parts.scheme.lower(), netloc, path, query, ""))


def url_sha256(url: str) -> str:
    return hashlib.sha256(normalize_url(url).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Expiry:
    expires_at: datetime | None
    basis: str  # valid_until | published_at | fetched_at | none
    date_unknown: bool
    stale: bool


def _require_utc(value: datetime, field: str) -> datetime:
    """无 tzinfo 的 naive 时间视为非法输入，不静默按本地时区解释（§5.2）。"""
    if value.tzinfo is None:
        raise SourceValidationError(f"{field} 必须是带时区的时间（UTC）")
    return value.astimezone(timezone.utc)


def resolve_expiry(
    *,
    published_at: datetime | None,
    fetched_at: datetime | None,
    valid_days: int | None,
    valid_until: datetime | None,
    kind: str | None = None,
    now: datetime | None = None,
) -> Expiry:
    """全仓唯一过期计算入口。优先级：valid_until → published_at+days → fetched_at+days → 永不过期。"""
    now_utc = _require_utc(now, "now") if now is not None else datetime.now(timezone.utc)
    if valid_until is not None:
        valid_until = _require_utc(valid_until, "valid_until")
    if published_at is not None:
        published_at = _require_utc(published_at, "published_at")
    if fetched_at is not None:
        fetched_at = _require_utc(fetched_at, "fetched_at")
    if valid_days is not None and valid_days < 0:
        raise SourceValidationError("valid_days 不能为负")
    if valid_days is not None and valid_until is not None:
        raise SourceValidationError("valid_days 与 valid_until 互斥，不能同时给出")

    timeliness_sensitive = kind in TIMELINESS_SENSITIVE_KINDS

    if valid_until is not None:
        return Expiry(valid_until, "valid_until", False, valid_until <= now_utc)
    if published_at is not None and valid_days is not None:
        expires = published_at + timedelta(days=valid_days)
        return Expiry(expires, "published_at", False, expires <= now_utc)
    if fetched_at is not None and valid_days is not None:
        expires = fetched_at + timedelta(days=valid_days)
        return Expiry(expires, "fetched_at", False, expires <= now_utc)
    # 无有效期：不判过期；时效敏感类型缺发布日期 → date_unknown
    return Expiry(None, "none", timeliness_sensitive and published_at is None, False)


@dataclass
class SourcePayload:
    kind: str
    title: str | None = None
    publisher: str | None = None
    url: str | None = None
    file_id: int | None = None
    published_at: datetime | None = None
    fetched_at: datetime | None = None
    content_sha256: str | None = None
    trust_level: int = 3
    valid_days: int | None = None
    valid_until: datetime | None = None
    note: str | None = None
    source_status: str = "registered"


def _validate_kind(kind: str) -> str:
    if kind not in SOURCE_KINDS:
        raise SourceValidationError(f"kind 非法：{kind}")
    return kind


def _validate_trust(trust_level: int) -> int:
    if not isinstance(trust_level, int) or not TRUST_LEVEL_MIN <= trust_level <= TRUST_LEVEL_MAX:
        raise SourceValidationError("trust_level 必须在 1..5")
    return trust_level


def _reject_unverifiable_status(source_status: str) -> str:
    """`reachable` / `identity_verified` 没有真实检查动作，服务层拒绝写入（§4.6 第 3 条）。"""
    if source_status not in SOURCE_STATUSES:
        raise SourceValidationError(f"source_status 非法：{source_status}")
    if source_status != "registered":
        raise SourceForbiddenError(
            "当前版本没有任何来源核验动作，禁止写入 reachable/identity_verified"
        )
    return source_status


def ensure_file_owned(db: Session, user_id: int, file_id: int | None) -> int | None:
    """来源只能关联本人文件：跨用户或不存在一律拒绝，且不区分两种情况（避免探测存在性）。"""
    if file_id is None:
        return None
    if not isinstance(file_id, int) or file_id <= 0:
        raise SourceValidationError("file_id 非法")
    owner = db.execute(
        select(KnowledgeFile.user_id).where(KnowledgeFile.id == file_id)
    ).scalar_one_or_none()
    if owner is None or owner != user_id:
        raise SourceValidationError("file_id 不存在或不属于当前账号")
    return file_id


def build_source(user_id: int, payload: SourcePayload, *, now: datetime | None = None) -> Source:
    """构造（不落库）一条来源，含 expires_at 物化与 date_unknown。"""
    kind = _validate_kind(payload.kind)
    trust_level = _validate_trust(payload.trust_level)
    source_status = _reject_unverifiable_status(payload.source_status)

    url = payload.url.strip() if payload.url else None
    digest = url_sha256(url) if url else None
    expiry = resolve_expiry(
        published_at=payload.published_at,
        fetched_at=payload.fetched_at,
        valid_days=payload.valid_days,
        valid_until=payload.valid_until,
        kind=kind,
        now=now,
    )
    return Source(
        owner_key=owner_key_for(user_id),
        user_id=user_id,
        visibility="private",
        kind=kind,
        publisher=payload.publisher,
        title=payload.title,
        url=url,
        url_sha256=digest,
        file_id=payload.file_id,
        published_at=payload.published_at,
        fetched_at=payload.fetched_at,
        content_sha256=payload.content_sha256,
        trust_level=trust_level,
        source_status=source_status,
        valid_days=payload.valid_days,
        valid_until=payload.valid_until,
        expires_at=expiry.expires_at,
        date_unknown=expiry.date_unknown,
        status="active",
        note=payload.note,
    )


def create_source(
    db: Session, user_id: int, payload: SourcePayload, *, now: datetime | None = None
) -> Source:
    """写一条本人来源；同 owner 同 URL 重复 → 409（唯一索引兜底 + 预检给友好错误）。

    file_id 必须属于当前用户，禁止跨用户关联文件。
    """
    ensure_file_owned(db, user_id, payload.file_id)
    row = build_source(user_id, payload, now=now)
    if row.url_sha256 is not None:
        existing = db.execute(
            select(Source.id).where(
                Source.owner_key == row.owner_key, Source.url_sha256 == row.url_sha256
            )
        ).first()
        if existing is not None:
            raise SourceValidationError("该链接已登记过（同一账号同一链接只允许一条）")
    db.add(row)
    try:
        db.commit()
    except IntegrityError as exc:  # 并发下的兜底
        db.rollback()
        raise SourceValidationError("该链接已登记过（同一账号同一链接只允许一条）") from exc
    db.refresh(row)
    return row


def update_source(
    db: Session, user: int, source_id: int, changes: dict, *, now: datetime | None = None
) -> Source:
    """仅本人可改；public 行 403；任一有效期输入变化同事务重算 expires_at（§5.3）。"""
    row = db.get(Source, source_id)
    if row is None or row.owner_key != owner_key_for(user):
        raise SourceForbiddenError("来源不存在或无权修改")
    if row.owner_key == PUBLIC_OWNER_KEY:
        raise SourceForbiddenError("公共来源任何用户不可写")

    if "file_id" in changes:
        row.file_id = ensure_file_owned(db, user, changes["file_id"])
    if "kind" in changes and changes["kind"] is not None:
        row.kind = _validate_kind(changes["kind"])
    if "trust_level" in changes and changes["trust_level"] is not None:
        row.trust_level = _validate_trust(changes["trust_level"])
    if "source_status" in changes and changes["source_status"] is not None:
        row.source_status = _reject_unverifiable_status(changes["source_status"])
    for field in ("title", "publisher", "note", "content_sha256"):
        if field in changes:
            setattr(row, field, changes[field])
    if "url" in changes:
        url = changes["url"].strip() if changes["url"] else None
        row.url = url
        row.url_sha256 = url_sha256(url) if url else None
    for field in ("published_at", "fetched_at", "valid_until"):
        if field in changes:
            value = changes[field]
            setattr(row, field, _require_utc(value, field) if value is not None else None)
    if "valid_days" in changes:
        row.valid_days = changes["valid_days"]
    if row.valid_days is not None and row.valid_until is not None:
        db.rollback()
        raise SourceValidationError("valid_days 与 valid_until 互斥，不能同时给出")

    expiry = resolve_expiry(
        published_at=row.published_at,
        fetched_at=row.fetched_at,
        valid_days=row.valid_days,
        valid_until=row.valid_until,
        kind=row.kind,
        now=now,
    )
    row.expires_at = expiry.expires_at
    row.date_unknown = expiry.date_unknown
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise SourceValidationError("该链接已登记过（同一账号同一链接只允许一条）") from exc
    db.refresh(row)
    return row


def soft_delete(db: Session, user_id: int, source_id: int) -> Source:
    row = db.get(Source, source_id)
    if row is None or row.owner_key != owner_key_for(user_id):
        raise SourceForbiddenError("来源不存在或无权删除")
    row.status = "blocked"
    db.commit()
    db.refresh(row)
    return row


def is_stale(row: Source, *, now: datetime | None = None) -> bool:
    now_utc = _require_utc(now, "now") if now is not None else datetime.now(timezone.utc)
    return row.expires_at is not None and row.expires_at <= now_utc


def visible_owner_keys(user_id: int) -> list[str]:
    """检索/列表统一谓词：本人 + public（只读）。"""
    return [owner_key_for(user_id), PUBLIC_OWNER_KEY]
