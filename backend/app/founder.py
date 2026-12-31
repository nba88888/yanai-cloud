"""创始人（唯一超级管理员）身份、权限与一次性初始化。

设计红线（对应创始人要求）：
* 代码里不出现任何固定账号、固定密码或默认口令；
* 初始化凭证只从环境变量读取（YANAI_FOUNDER_INIT_TOKEN），并且全库只允许成功初始化一次；
* 创始人身份不能通过普通注册、改客户端参数或伪造请求获得：普通注册接口固定写 role='user'；
* 所有高权限动作都写 security_events 审计（谁、什么时候、做了什么、结果如何）；
* 创始人永久免费：配额闸门对 role='founder' 直接放行，但仍照常记录真实用量，供内部成本中心统计。
"""

from __future__ import annotations

import hmac
import re
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models import (
    Conversation,
    KnowledgeFile,
    Memory,
    ModelUsage,
    User,
    UserDevice,
    UserSession,
)
from app.sessions import log_event

ROLE_USER = "user"
ROLE_ADMIN = "admin"
ROLE_FOUNDER = "founder"

_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,}$")
MIN_TOKEN_LEN = 16


def normalize_email(raw: str) -> str:
    email = (raw or "").strip().lower()
    if not _EMAIL_RE.match(email):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "邮箱格式不正确")
    return email


def founder_token() -> str:
    token = (settings.founder_init_token or "").strip()
    if len(token) < MIN_TOKEN_LEN:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "创始人初始化未配置：需要先在服务端环境变量设置 YANAI_FOUNDER_INIT_TOKEN（至少 16 位随机串）",
        )
    return token


def get_founder(db: Session) -> User | None:
    return db.scalar(select(User).where(User.role == ROLE_FOUNDER).limit(1))


def is_founder(user: User | None) -> bool:
    return bool(user is not None and user.role == ROLE_FOUNDER)


def init_founder(db: Session, request: Request, raw_email: str, token: str) -> User:
    """一次性把指定邮箱升级为创始人。

    成功条件：服务端已配置初始化口令 + 口令正确 + 目前还没有创始人。
    任何一步不满足都会拒绝并写审计，绝不"差不多就放行"。
    """
    expected = founder_token()
    if not hmac.compare_digest(token or "", expected):
        log_event(db, "founder_init_denied", request, detail="口令不正确")
        raise HTTPException(status.HTTP_403_FORBIDDEN, "初始化口令不正确")

    email = normalize_email(raw_email)
    existing = get_founder(db)
    if existing is not None:
        log_event(db, "founder_init_denied", request, user_id=existing.id, detail="创始人已存在")
        raise HTTPException(status.HTTP_409_CONFLICT, "创始人已经初始化过，不能再次初始化")

    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        # 创始人不需要密码：后续用邮箱验证码登录即可，密码是可选备用方式
        user = User(email=email, password_hash=None, display_name="创始人", is_guest=False, role=ROLE_FOUNDER)
        db.add(user)
    else:
        if user.is_guest:
            # 访客没有邮箱，理论上不会走到这里；真走到也只升级角色，不另建账号
            user.is_guest = False
        user.role = ROLE_FOUNDER
        if not (user.display_name or "").strip() or user.display_name == "盐AI用户":
            user.display_name = "创始人"
    try:
        db.commit()
    except IntegrityError:
        # 并发初始化时数据库唯一索引只放一个人进来，另一个人必须失败（不是"都成功"）
        db.rollback()
        log_event(db, "founder_init_denied", request, detail="并发初始化，已存在创始人")
        raise HTTPException(status.HTTP_409_CONFLICT, "创始人已经初始化过，不能再次初始化")
    db.refresh(user)
    log_event(db, "founder_init", request, user_id=user.id, detail=f"创始人初始化成功：{email}")
    return user


def grant_admin(db: Session, request: Request, founder: User, raw_email: str) -> User:
    if not is_founder(founder):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "只有创始人可以授予管理员权限")
    email = normalize_email(raw_email)
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "该邮箱还没有注册，请让对方先用邮箱登录一次")
    if user.role == ROLE_FOUNDER:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "创始人本身就是最高权限，无需授予")
    user.role = ROLE_ADMIN
    db.commit()
    log_event(db, "admin_granted", request, user_id=founder.id, detail=f"授予管理员：{email}")
    return user


def revoke_admin(db: Session, request: Request, founder: User, user_id: int) -> User:
    if not is_founder(founder):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "只有创始人可以撤销管理员权限")
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "用户不存在")
    if user.role == ROLE_FOUNDER:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "不能撤销创始人权限")
    if user.role != ROLE_ADMIN:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "该用户不是管理员")
    user.role = ROLE_USER
    db.commit()
    log_event(db, "admin_revoked", request, user_id=founder.id, detail=f"撤销管理员：user_id={user_id}")
    return user


def founder_overview(db: Session) -> dict:
    """内部成本中心的基础真实数据（全部来自数据库计数，不伪造、不估算）。"""
    now = datetime.now(timezone.utc)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = day_start.replace(day=1)

    def count(model, *conds) -> int:
        stmt = select(func.count()).select_from(model)
        for c in conds:
            stmt = stmt.where(c)
        return int(db.scalar(stmt) or 0)

    def tokens_since(start: datetime) -> dict:
        calls, prompt, completion = db.execute(
            select(
                func.count(ModelUsage.id),
                func.coalesce(func.sum(ModelUsage.prompt_tokens), 0),
                func.coalesce(func.sum(ModelUsage.completion_tokens), 0),
            ).where(ModelUsage.created_at >= start)
        ).one()
        return {
            "calls": int(calls or 0),
            "prompt_tokens": int(prompt or 0),
            "completion_tokens": int(completion or 0),
            "tokens": int(prompt or 0) + int(completion or 0),
        }

    users_total = count(User)
    guests = count(User, User.is_guest.is_(True))
    admins = count(User, User.role == ROLE_ADMIN)
    storage_bytes = int(db.scalar(select(func.coalesce(func.sum(KnowledgeFile.size_bytes), 0))) or 0)
    active_sessions = count(UserSession, UserSession.revoked_at.is_(None), UserSession.expires_at > now)

    return {
        "generated_at": now.isoformat(),
        "billing_enabled": False,
        "users": {
            "total": users_total,
            "guests": guests,
            "formal": users_total - guests,
            "admins": admins,
            "founders": count(User, User.role == ROLE_FOUNDER),
            "new_today": count(User, User.created_at >= day_start),
        },
        "devices": {"total": count(UserDevice), "active_sessions": active_sessions},
        "content": {
            "conversations": count(Conversation),
            "memories": count(Memory),
            "files": count(KnowledgeFile),
            "storage_bytes": storage_bytes,
        },
        "model_usage": {
            "today": tokens_since(day_start),
            "month": tokens_since(month_start),
            "total": tokens_since(datetime(1970, 1, 1, tzinfo=timezone.utc)),
        },
        "notes": [
            "当前阶段全部用户免费，billing_enabled 恒为 false，不会产生任何扣费。",
            "这里只统计数量与用量，不读取任何用户的聊天正文和个人记忆内容。",
        ],
    }
