import hashlib
import secrets
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt

from app.config import settings

ALGORITHM = "HS256"
_BCRYPT_ROUNDS = 12
# bcrypt 只处理前 72 字节，超长输入会被静默截断：65 字节之后的内容丢了也不会报错，
# 结果就是“前 72 字节相同的两个不同密码”可以互相登录。这里统一按字节明确拒绝，绝不截断。
BCRYPT_MAX_PASSWORD_BYTES = 72
WEAK_PASSWORDS = {
    "12345678", "123456789", "1234567890", "password", "password1", "qwertyui",
    "11111111", "88888888", "abc12345", "iloveyou", "admin123", "yanai1234",
}


def password_bytes(password: str) -> int:
    """密码的 UTF-8 字节长度（bcrypt 的上限按字节算，一个汉字占 3 字节）。"""
    return len(password.encode("utf-8"))


def _prehash(plain: str) -> bytes:
    """先 SHA-256 再交给 bcrypt。

    bcrypt 只处理前 72 字节，直接传入会让 72 字节以后的内容被静默丢弃
    （两个长密码可能等价）。这里统一先做 SHA-256，得到固定 32 字节摘要，
    保证 bcrypt 这一段永远不会截断内容；长度上限由 password_problem() 明确拒绝。
    """
    return hashlib.sha256(plain.encode("utf-8")).digest()


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(_prehash(plain), bcrypt.gensalt(rounds=_BCRYPT_ROUNDS)).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    # 超长密码直接判失败，不做任何截断：否则前 72 字节相同的两个密码会被当作同一个
    if password_bytes(plain) > BCRYPT_MAX_PASSWORD_BYTES:
        return False
    raw = hashed.encode("utf-8")
    try:
        if bcrypt.checkpw(_prehash(plain), raw):
            return True
    except (ValueError, TypeError):
        return False
    # 兼容第二阶段的旧哈希（未做 SHA-256 预哈希）。plain 已限制为 ≤72 字节，
    # 这里的切片不会再丢内容，只用于让旧哈希继续校验通过。
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), raw)
    except (ValueError, TypeError):
        return False


def password_problem(password: str) -> str | None:
    """返回不通过的原因，通过则返回 None。"""
    if len(password) < settings.password_min_length:
        return f"密码至少 {settings.password_min_length} 位"
    over = password_bytes(password) - BCRYPT_MAX_PASSWORD_BYTES
    if over > 0:
        # 明确拒绝而不是静默截断：bcrypt 只处理前 72 字节
        return (
            f"密码最长 {BCRYPT_MAX_PASSWORD_BYTES} 字节（中文等多字节字符按字节计算），"
            f"当前 {password_bytes(password)} 字节，超出 {over} 字节"
        )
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
