"""第十四阶段：账号数据导出与注销（数据权益），严格只影响本人。"""

import os

os.environ.setdefault("SECRET_KEY", "test-secret-key-0123456789abcdef0123456789abcdef")


def _guest(c):
    res = c.post("/api/v1/auth/guest", headers={"X-Device-Platform": "ios"})
    assert res.status_code == 201, res.text
    return res.json()


def _h(body):
    return {"Authorization": f"Bearer {body['access_token']}"}


def test_export_contains_only_my_data(client_factory):
    a = client_factory()
    b = client_factory()
    ua = _guest(a)
    ub = _guest(b)
    conv_a = a.post("/api/v1/conversations", json={"title": "甲的对话"}, headers=_h(ua)).json()
    a.post(
        f"/api/v1/conversations/{conv_a['id']}/messages",
        json={"role": "user", "content": "甲说过的话"},
        headers=_h(ua),
    )
    b.post("/api/v1/conversations", json={"title": "乙的对话"}, headers=_h(ub))

    res = a.get("/api/v1/account/export", headers=_h(ua))
    assert res.status_code == 200, res.text
    data = res.json()
    titles = [c["title"] for c in data["conversations"]]
    assert titles == ["甲的对话"], "导出里不能出现别人的对话"
    assert data["user"]["id"] == ua["user"]["id"]
    assert "乙的对话" not in str(data)
    assert data["usage"]["tier"] == "free"


def test_delete_requires_explicit_confirmation(client_factory):
    c = client_factory()
    body = _guest(c)
    res = c.request("DELETE", "/api/v1/account", json={"confirm": "随便写写"}, headers=_h(body))
    assert res.status_code == 400
    assert "注销我的账号" in res.json()["detail"]
    # 没删掉
    assert c.get("/api/v1/auth/me", headers=_h(body)).status_code == 200


def test_delete_removes_only_my_account(client_factory):
    a = client_factory()
    b = client_factory()
    ua = _guest(a)
    ub = _guest(b)
    a.post("/api/v1/conversations", json={"title": "甲"}, headers=_h(ua))

    res = a.request("DELETE", "/api/v1/account", json={"confirm": "注销我的账号"}, headers=_h(ua))
    assert res.status_code == 200, res.text
    # 甲的令牌失效
    assert a.get("/api/v1/auth/me", headers=_h(ua)).status_code == 401
    # 乙完全不受影响
    assert b.get("/api/v1/auth/me", headers=_h(ub)).status_code == 200
    assert len(b.get("/api/v1/conversations", headers=_h(ub)).json()) == 0
