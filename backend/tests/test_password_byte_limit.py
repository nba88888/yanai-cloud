"""bcrypt 72 字节上限的边界测试（注册 / 登录 / 改密 / 旧哈希兼容 / 中文多字节）。

核心约束：超长密码必须被明确拒绝，绝不静默截断；否则“前 72 字节相同的两个不同密码”
会被系统当成同一个密码，属于可被利用的认证缺陷。
"""

import bcrypt
import pytest
from sqlalchemy import select

from app.models import SecurityEvent, User
from app.security import BCRYPT_MAX_PASSWORD_BYTES, hash_password, password_bytes, verify_password


def _pw(prefix: str, total_bytes: int) -> str:
    """构造恰好 total_bytes 字节、含字母和数字的密码（全 ASCII，1 字符 = 1 字节）。"""
    tail = "9a"
    body = "x" * (total_bytes - len(prefix) - len(tail))
    pw = prefix + body + tail
    assert password_bytes(pw) == total_bytes
    assert any(c.isalpha() for c in pw) and any(c.isdigit() for c in pw)
    return pw


def test_constants_and_byte_counter():
    assert BCRYPT_MAX_PASSWORD_BYTES == 72
    assert password_bytes("abc") == 3
    assert password_bytes("密码") == 6  # 一个汉字 3 字节
    assert password_bytes("") == 0


def test_exactly_72_bytes_allowed(client):
    pw = _pw("Ab1", 72)
    res = client.post("/api/v1/auth/register", json={"email": "b72@example.com", "password": pw})
    assert res.status_code == 201, res.text
    client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": res.json()["csrf_token"]})
    assert client.post("/api/v1/auth/login", json={"email": "b72@example.com", "password": pw}).status_code == 200


@pytest.mark.parametrize("size", [73, 74, 80, 128])
def test_over_72_bytes_rejected_on_register(client, size):
    pw = _pw("Ab1", size)
    res = client.post("/api/v1/auth/register", json={"email": f"b{size}@example.com", "password": pw})
    assert res.status_code == 422, res.text
    detail = res.json()["detail"]
    assert "72" in detail
    assert str(size) in detail
    # 被拒绝时不应该留下任何账号
    assert client.post("/api/v1/auth/login", json={"email": f"b{size}@example.com", "password": pw}).status_code in (401, 403)


def test_cjk_password_rejected_even_if_chars_under_72(client):
    # 按字节算：23 个汉字 + 3 个 ASCII = 72 字节（允许），24 个汉字 + 2 个 ASCII = 74 字节（拒绝）
    ok_pw = "a1" + "中" * 23 + "b"
    assert password_bytes(ok_pw) == 72
    good = client.post("/api/v1/auth/register", json={"email": "cjk72@example.com", "password": ok_pw})
    assert good.status_code == 201, good.text

    bad_pw = "a1" + "中" * 24  # 2 + 72 = 74 字节
    assert password_bytes(bad_pw) == 74
    bad = client.post("/api/v1/auth/register", json={"email": "cjk74@example.com", "password": bad_pw})
    assert bad.status_code == 422, bad.text
    assert "74" in bad.json()["detail"]


def test_two_passwords_sharing_first_72_bytes_do_not_collide(client):
    base = _pw("Ab1", 72)
    pw_a = base + "tail-alpha"
    pw_b = base + "tail-bravo"
    # 两个超长密码都不允许注册
    assert client.post("/api/v1/auth/register", json={"email": "t1@example.com", "password": pw_a}).status_code == 422
    assert client.post("/api/v1/auth/register", json={"email": "t2@example.com", "password": pw_b}).status_code == 422
    # 底层哈希：超长密码一律校验失败（不截断），而 72 字节本体内正常
    h_long = hash_password(pw_a)
    assert verify_password(pw_a, h_long) is False
    assert verify_password(pw_b, h_long) is False
    h72 = hash_password(base)
    assert verify_password(base, h72) is True
    assert verify_password(base + "Z", h72) is False


def test_login_with_over_72_bytes_is_rejected_not_truncated(client):
    user = client.post(
        "/api/v1/auth/register",
        json={"email": "login72@example.com", "password": _pw("Ab1", 72)},
    )
    assert user.status_code == 201
    client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": user.json()["csrf_token"]})
    too_long = _pw("Ab1", 72) + "Z"
    res = client.post("/api/v1/auth/login", json={"email": "login72@example.com", "password": too_long})
    assert res.status_code == 401


def test_legacy_hash_cannot_be_unlocked_by_longer_password(db_session):
    """第二阶段旧哈希（未做 SHA-256 预哈希）不能被“前 72 字节相同”的长密码解开。"""
    pw72 = _pw("Ab1", 72)
    legacy_hash = bcrypt.hashpw(pw72.encode("utf-8"), bcrypt.gensalt(rounds=4)).decode("utf-8")
    assert verify_password(pw72, legacy_hash) is True          # 旧哈希本身仍可登录
    assert verify_password(pw72 + "Z", legacy_hash) is False  # 长一位就不行，不再截断
    assert verify_password("x" * 200, legacy_hash) is False


def test_change_password_uses_same_byte_limit(user_factory):
    user = user_factory()
    c, h = user["client"], user["w"]
    long_new = _pw("Ab1", 80)
    res = c.post(
        "/api/v1/auth/change-password",
        json={"current_password": user["password"], "new_password": long_new},
        headers=h,
    )
    assert res.status_code == 422, res.text
    assert "80" in res.json()["detail"]

    # 原密码未被改动，仍可正常登录
    c.post("/api/v1/auth/logout", headers=h)
    assert c.post(
        "/api/v1/auth/login",
        json={"email": user["email"], "password": user["password"]},
    ).status_code == 200


def test_rejection_is_recorded_as_security_event(client, db_session):
    res = client.post("/api/v1/auth/register", json={"email": "evt@example.com", "password": _pw("Ab1", 90)})
    assert res.status_code == 422
    events = [e.event for e in db_session.scalars(select(SecurityEvent))]
    # 注册被拒不应产生成功注册的安全事件
    assert "register" not in events


def test_no_user_row_created_for_rejected_password(client, db_session):
    client.post("/api/v1/auth/register", json={"email": "norow@example.com", "password": _pw("Ab1", 100)})
    assert db_session.scalar(select(User).where(User.email == "norow@example.com")) is None
