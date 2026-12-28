import hashlib
import secrets
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt

from app.config import settings

ALGORITHM = "HS256"
_BCRYPT_ROUNDS = 12
WEAK_PASSWORDS = {
    "12345678", "123456789", "1234567890", "password", "password1", "qwertyui",
    "11111111", "88888888", "abc12345", "iloveyou", "admin123", "yanai1234",
}


def _prehash(plain: str) -> bytes:
    """先 SHA-256 再交给 bcrypt。

    bcrypt 只处理前 72 字节，直接传入会让 72 字节以后的内容被静默丢弃
    （两个长密码可能等价）。这里统一先做 SHA-256，得到固定 32 字节摘要，
    从而支持任意长度密码且不截断。
    """
    return hashlib.sha256(plain.encode("utf-8")).digest()


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(_prehash(plain), bcrypt.gensalt(rounds=_BCRYPT_ROUNDS)).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    raw = hashed.encode("utf-8")
    try:
        if bcrypt.checkpw(_prehash(plain), raw):
            return True
    except (ValueError, TypeError):
        return False
    # 兼容第二阶段的旧哈希（未做 SHA-256 预哈希，按 72 字节截断）
    try:
        return bcrypt.checkpw(plain.encode("utf-8")[:72], raw)
    except (ValueError, TypeError):
        return False


def password_problem(password: str) -> str | None:
    """返回不通过的原因，通过则返回 None。"""
    if len(password) < settings.password_min_length:
        return f"密码至少 {settings.password_min_length} 位"
    if len(password) > 128:
        return "密码最长 128 位"
    if not any(c.isalpha() for c in password):
        return "密码必须包含字母"
    if not any(c.isdigit() for c in password):
        return "密码必须包含数字"
    if password.lower() in WEAK_PASSWORDS:
        return "密码过于常见，请换一个"
    return None


def create_access_token(user_id: int, session_id: int) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "sid": session_id,
        "typ": "access",
        "exp": now + timedelta(minutes=settings.access_token_expire_minutes),
        "iat": now,
    }
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict | None:
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None
    if payload.get("typ") != "access":
        return None
    return payload


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def token_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def new_csrf_token() -> str:
    return secrets.token_urlsafe(24)
