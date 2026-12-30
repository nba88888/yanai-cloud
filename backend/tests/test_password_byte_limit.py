"""bcrypt 72 字节上限的边界测试。

背景：bcrypt 只处理前 72 字节，超长密码会被静默截断，导致“前 72 字节相同的两个密码”
互相可登录。现在的契约是——超过 72 字节明确拒绝，任何位置都不做截断。
"""
import pytest

from app.security import (
    BCRYPT_MAX_PASSWORD_BYTES,
    hash_password,
    password_bytes,
    password_problem,
    verify_password,
)

EXACT_72 = "A1" + "x" * 70              # 72 字节
OVER_73 = EXACT_72 + "y"                 # 73 字节，前 72 字节与 EXACT_72 相同
CJK_71 = "a1" + "密" * 23                # 2 + 69 = 71 字节
CJK_74 = "a1" + "密" * 24                # 2 + 72 = 74 字节


def test_limit_is_72_bytes():
    assert BCRYPT_MAX_PASSWORD_BYTES == 72


def test_password_bytes_counts_utf8_not_characters():
    assert password_bytes(EXACT_72) == 72
    assert password_bytes(CJK_71) == 71
    assert password_bytes(CJK_74) == 74
    assert len(CJK_74) == 26  # 字符数只有 26，但字节数超限


@pytest.mark.parametrize("pw", [EXACT_72, CJK_71, "yanai2026pass"])
def test_password_problem_accepts_at_limit_and_normal(pw):
    assert password_problem(pw) is None


@pytest.mark.parametrize("pw", [OVER_73, CJK_74, EXACT_72 + "z" * 10])
def test_password_problem_rejects_over_limit_with_clear_message(pw):
    problem = password_problem(pw)
    assert problem is not None
    assert "72" in problem
    # 明确说出当前字节数，而不是含糊的“太长”
    assert str(password_bytes(pw)) in problem


def test_verify_password_refuses_over_limit():
    hashed = hash_password(EXACT_72)
    assert verify_password(EXACT_72, hashed) is True
    # 73 字节、前 72 字节一致：必须 False（截断实现下这里会是 True）
    assert verify_password(OVER_73, hashed) is False
    assert verify_password(CJK_74, hashed) is False


def test_two_over_limit_passwords_are_not_equivalent():
    """两个只有 72 字节之后才不同的超长密码，绝不能互相通过。"""
    pw_a = EXACT_72 + "alpha-9"
    pw_b = EXACT_72 + "bravo-8"
    assert pw_a.encode()[:72] == pw_b.encode()[:72]
    hashed_a = hash_password(pw_a)
    # hash 侧仍能正常工作（内部 SHA-256 预哈希），但校验侧一律拒绝超长输入
    assert verify_password(pw_a, hashed_a) is False
    assert verify_password(pw_b, hashed_a) is False


def test_register_rejects_73_bytes(client):
    res = client.post("/api/v1/auth/register", json={"email": "b72a@example.com", "password": OVER_73})
    assert res.status_code == 422
    assert "72" in res.json()["detail"]


def test_register_rejects_multibyte_over_limit(client):
    res = client.post("/api/v1/auth/register", json={"email": "b72b@example.com", "password": CJK_74})
    assert res.status_code == 422
    assert "74" in res.json()["detail"]


def test_register_accepts_exactly_72_bytes(client):
    res = client.post("/api/v1/auth/register", json={"email": "b72c@example.com", "password": EXACT_72})
    assert res.status_code == 201, res.text
    assert res.json()["user"]["email"] == "b72c@example.com"


def test_register_accepts_multibyte_under_limit(client):
    res = client.post("/api/v1/auth/register", json={"email": "b72d@example.com", "password": CJK_71})
    assert res.status_code == 201, res.text


def test_login_with_over_limit_password_is_rejected_not_matched(client):
    """注册用 72 字节，登录用 73 字节（前 72 字节相同）：必须 401，不能因为截断而放行。"""
    reg = client.post("/api/v1/auth/register", json={"email": "b72e@example.com", "password": EXACT_72})
    assert reg.status_code == 201
    client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": reg.json()["csrf_token"]})

    bad = client.post("/api/v1/auth/login", json={"email": "b72e@example.com", "password": OVER_73})
    assert bad.status_code == 401
    # 登录失败只给统一提示，不泄露“密码超长/字节数”这类细节
    assert "72" not in bad.text and "字节" not in bad.text

    good = client.post("/api/v1/auth/login", json={"email": "b72e@example.com", "password": EXACT_72})
    assert good.status_code == 200


def test_change_password_rejects_over_limit(client_factory, user_factory):
    user = user_factory()
    client = user["client"]
    headers = {**user["w"]}
    res = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": user["password"], "new_password": OVER_73},
        headers=headers,
    )
    assert res.status_code == 422
    assert "72" in res.json()["detail"]
    # 旧密码仍然有效，没有被改坏
    client.post("/api/v1/auth/logout", headers={**user["w"]})
    assert client.post("/api/v1/auth/login",
                       json={"email": user["email"], "password": user["password"]}).status_code == 200
