"""邮箱验证码 / 登录链接：在既有账号体系上增加"免密码登录"通道。

设计原则：
* 库里只存 HMAC 哈希，验证码与链接令牌的明文只在发送/返回给本人的那一刻存在；
* 验证码有有效期、最大尝试次数、发送频率限制，单次使用即作废；
* 邮件通道未配置时**不伪造成功**：开发环境走控制台通道并回传 dev_code，
  生产环境直接 503 并给出中文原因，绝不假装已发送。
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import EmailLoginCode, EmailMagicLink

logger = logging.getLogger("yanai.email_auth")


class MailerNotReady(RuntimeError):
    """生产环境没有配置任何邮件通道时的明确失败，不允许静默降级。"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _digest(value: str) -> str:
    key = settings.secret_key.encode("utf-8")
    return hmac.new(key, value.encode("utf-8"), hashlib.sha256).hexdigest()


def hash_code(email: str, purpose: str, code: str) -> str:
    return _digest(f"code:{purpose}:{email.lower().strip()}:{code}")


def hash_link_token(token: str) -> str:
    return _digest(f"link:{token}")


def generate_code() -> str:
    """6 位数字验证码，避免用户输入负担。"""
    return f"{secrets.randbelow(1_000_000):06d}"


def generate_link_token() -> str:
    return secrets.token_urlsafe(32)


def mailer_ready() -> bool:
    if settings.smtp_host:
        return True
    return not settings.is_production


def send_email(to: str, subject: str, body: str) -> None:
    """发送邮件。开发环境写日志，生产环境必须配置 SMTP，否则抛 MailerNotReady。"""
    if settings.smtp_host:
        msg = EmailMessage()
        msg["From"] = settings.smtp_from or settings.smtp_username or "no-reply@localhost"
        msg["To"] = to
        msg["Subject"] = subject
        msg.set_content(body)
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
            if settings.smtp_starttls:
                smtp.starttls()
            if settings.smtp_username:
                smtp.login(settings.smtp_username, settings.smtp_password or "")
            smtp.send_message(msg)
        logger.info("验证码邮件已通过 SMTP 发送给 %s", to)
        return
    if settings.is_production:
        raise MailerNotReady("生产环境未配置邮件服务（SMTP），无法发送验证码")
    logger.warning("开发环境未配置 SMTP，验证码只写日志，不真正发信：收件人=%s", to)


def _rate_limited(db: Session, email: str) -> bool:
    window_start = _now() - timedelta(minutes=settings.email_send_window_minutes)
    sent = db.scalar(
        select(func.count(EmailLoginCode.id)).where(
            EmailLoginCode.email == email, EmailLoginCode.created_at >= window_start
        )
    )
    return (sent or 0) >= settings.email_send_max_per_window


def issue_code(db: Session, email: str, purpose: str) -> tuple[str, EmailLoginCode]:
    """生成并保存验证码；同一邮箱同一时间只保留最新一条有效码。"""
    email = email.lower().strip()
    if _rate_limited(db, email):
        raise PermissionError("验证码发送过于频繁，请稍后再试")
    # 旧码一律作废，避免多条同时可用
    db.query(EmailLoginCode).filter(
        EmailLoginCode.email == email, EmailLoginCode.consumed_at.is_(None)
    ).update({EmailLoginCode.consumed_at: _now()}, synchronize_session=False)
    code = generate_code()
    row = EmailLoginCode(
        email=email,
        code_hash=hash_code(email, purpose, code),
        purpose=purpose,
        expires_at=_now() + timedelta(seconds=settings.email_code_ttl_seconds),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return code, row


def verify_code(db: Session, email: str, code: str, purpose: str) -> str:
    """校验验证码；返回 ok / invalid / expired / locked，调用方按结果给出中文提示。"""
    email = email.lower().strip()
    row = db.scalar(
        select(EmailLoginCode)
        .where(EmailLoginCode.email == email, EmailLoginCode.purpose == purpose)
        .order_by(EmailLoginCode.id.desc())
    )
    if row is None or row.consumed_at is not None:
        return "invalid"
    if row.expires_at <= _now():
        return "expired"
    if row.attempts >= settings.email_code_max_attempts:
        return "locked"
    if not hmac.compare_digest(row.code_hash, hash_code(email, purpose, code.strip())):
        row.attempts += 1
        db.commit()
        return "invalid"
    row.consumed_at = _now()
    db.commit()
    return "ok"


def issue_magic_link(db: Session, email: str) -> str:
    """生成登录链接令牌（明文只返回一次，用于拼链接发给用户）。"""
    email = email.lower().strip()
    if _rate_limited(db, email):
        raise PermissionError("登录链接发送过于频繁，请稍后再试")
    token = generate_link_token()
    db.add(
        EmailMagicLink(
            email=email,
            token_hash=hash_link_token(token),
            expires_at=_now() + timedelta(seconds=settings.email_link_ttl_seconds),
        )
    )
    db.commit()
    return token


def consume_magic_link(db: Session, token: str) -> str | None:
    """消费登录链接令牌，成功返回邮箱，失败返回 None。"""
    row = db.scalar(select(EmailMagicLink).where(EmailMagicLink.token_hash == hash_link_token(token)))
    if row is None or row.consumed_at is not None or row.expires_at <= _now():
        return None
    row.consumed_at = _now()
    db.commit()
    return row.email
