"""第十四阶段：免费额度计量与保护（不收费、不自动购买、不产生付费调用）。"""

import os

os.environ.setdefault("SECRET_KEY", "test-secret-key-0123456789abcdef0123456789abcdef")

from app import quota  # noqa: E402


def _guest(c):
    res = c.post("/api/v1/auth/guest", headers={"X-Device-Platform": "ios"})
    assert res.status_code == 201, res.text
    return res.json()


def _h(body):
    return {"Authorization": f"Bearer {body['access_token']}"}


def test_usage_limits_reports_free_tier_without_billing(client_factory):
    c = client_factory()
    body = _guest(c)
    res = c.get("/api/v1/usage/limits", headers=_h(body))
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["tier"] == "free"
    assert data["billing_enabled"] is False
    assert data["daily"]["limit_tokens"] == quota.FREE_TIER["daily_tokens"]
    assert data["storage"]["files"] == 0


def test_chat_is_blocked_when_daily_calls_exhausted(client_factory, monkeypatch):
    monkeypatch.setitem(quota.FREE_TIER, "daily_calls", 0)
    c = client_factory()
    body = _guest(c)
    conv = c.post("/api/v1/conversations", json={"title": "额度测试"}, headers=_h(body)).json()
    res = c.post(
        "/api/v1/chat/stream",
        json={"conversation_id": conv["id"], "content": "你好"},
        headers=_h(body),
    )
    assert res.status_code == 429, res.text
    assert "明天" in res.json()["detail"]
    # 被拒绝时不应写入任何模型调用记录（证明没有偷偷调用模型）
    summary = c.get("/api/v1/usage/summary", headers=_h(body)).json()
    total_calls = sum(row["calls"] for row in summary.get("by_model", []))
    assert total_calls == 0


def test_chat_blocked_when_tokens_exhausted(client_factory, monkeypatch):
    monkeypatch.setitem(quota.FREE_TIER, "daily_tokens", 10)
    c = client_factory()
    body = _guest(c)
    conv = c.post("/api/v1/conversations", json={"title": "额度测试2"}, headers=_h(body)).json()

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.models import ModelUsage

    eng = create_engine(os.environ["DATABASE_URL"], future=True)
    Session = sessionmaker(bind=eng)
    with Session() as s:
        s.add(
            ModelUsage(
                user_id=body["user"]["id"],
                model_slug="stub-model",
                provider="stub",
                prompt_tokens=100,
                completion_tokens=50,
                usage_source="provider",
                status="ok",
            )
        )
        s.commit()
    eng.dispose()

    res = c.post(
        "/api/v1/chat/stream",
        json={"conversation_id": conv["id"], "content": "你好"},
        headers=_h(body),
    )
    assert res.status_code == 429
    assert "免费额度" in res.json()["detail"]


def test_upload_blocked_when_storage_full(client_factory, monkeypatch):
    monkeypatch.setitem(quota.FREE_TIER, "storage_bytes", 10)
    c = client_factory()
    body = _guest(c)
    res = c.post(
        "/api/v1/knowledge/files",
        files={"file": ("笔记.txt", "这是一段超过十个字节的文本内容".encode("utf-8"), "text/plain")},
        headers=_h(body),
    )
    assert res.status_code == 429, res.text
    assert "存储" in res.json()["detail"]


def test_limits_survive_for_guest_after_upgrade(client_factory):
    """访客升级后计量仍挂在同一个 user_id 上，不会重置或丢数据。"""
    c = client_factory()
    guest = _guest(c)
    before = c.get("/api/v1/usage/limits", headers=_h(guest)).json()
    email = "quota-upgrade@example.com"
    code = c.post("/api/v1/auth/email/code", json={"email": email, "purpose": "upgrade"}).json()["dev_code"]
    up = c.post(
        "/api/v1/auth/email/verify",
        json={"email": email, "code": code, "upgrade": True},
        headers=_h(guest),
    ).json()
    after = c.get("/api/v1/usage/limits", headers=_h(up)).json()
    assert up["user"]["id"] == guest["user"]["id"]
    assert after["daily"]["calls"] == before["daily"]["calls"]
