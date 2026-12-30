"""第二阶段回归测试（已适配第三阶段的 Cookie 会话鉴权）。"""

from urllib.parse import quote

from sqlalchemy import select, text

from app.main import APP_STAGE, APP_VERSION
from app.models import Message, User


def test_db_health_reports_real_tables(client):
    res = client.get("/api/v1/health/db")
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert {"users", "conversations", "messages", "user_devices", "user_sessions"} <= set(body["tables"])


def test_migration_created_expected_schema(engine):
    with engine.connect() as conn:
        tables = {r[0] for r in conn.execute(
            text("select tablename from pg_tables where schemaname='public'")
        )}
        assert {"users", "conversations", "messages", "user_devices", "user_sessions",
                "login_throttle", "security_events", "alembic_version"} <= tables
        version = conn.execute(text("select version_num from alembic_version")).scalar_one()
        assert version


def test_password_is_hashed_not_plaintext(db_session, user_factory):
    user = user_factory(password="yanai2026pass")
    row = db_session.execute(select(User).where(User.id == user["id"])).scalar_one()
    assert row.password_hash != "yanai2026pass"
    assert row.password_hash.startswith("$2b$")
    assert "yanai2026pass" not in row.password_hash


def test_duplicate_email_rejected(client, user_factory):
    user = user_factory()
    res = client.post("/api/v1/auth/register", json={"email": user["email"], "password": "anotherPass123"})
    assert res.status_code == 409


def test_login_and_wrong_password(client, user_factory):
    user = user_factory()
    ok = client.post("/api/v1/auth/login", json={"email": user["email"], "password": user["password"]})
    assert ok.status_code == 200
    assert ok.json()["session_id"] and "yanai_access" in ok.cookies
    bad = client.post("/api/v1/auth/login", json={"email": user["email"], "password": "wrong-password"})
    assert bad.status_code == 401
    ghost = client.post("/api/v1/auth/login", json={"email": "nobody@example.com", "password": "whatever1"})
    assert ghost.status_code == 401


def test_login_records_device_name(db_session, user_factory, client_factory):
    user = user_factory(device="Windows 桌面端")
    phone = client_factory()
    res = phone.post("/api/v1/auth/login",
                     json={"email": user["email"], "password": user["password"]},
                     headers={"X-Device-Name": quote("iPhone 15 手机"), "X-Device-Platform": "iOS"})
    assert res.status_code == 200
    rows = db_session.execute(text(
        "select device_name from user_sessions where user_id = :uid order by device_name"
    ), {"uid": user["id"]}).scalars().all()
    assert set(rows) == {"Windows 桌面端", "iPhone 15 手机"}


def test_conversations_require_auth(client):
    assert client.get("/api/v1/conversations").status_code == 401
    assert client.post("/api/v1/conversations", json={}).status_code in (401, 403)
    assert client.get("/api/v1/conversations/1").status_code == 401
    assert client.delete("/api/v1/conversations/1").status_code in (401, 403)
    assert client.post("/api/v1/conversations/1/messages", json={"content": "hi"}).status_code in (401, 403)


def test_bogus_token_cookie_rejected(client):
    res = client.get("/api/v1/conversations", cookies={"yanai_access": "not-a-real-token"})
    assert res.status_code == 401


def test_conversation_crud(user_factory):
    user = user_factory()
    c = user["client"]
    created = c.post("/api/v1/conversations", json={"title": "第二个阶段"}, headers=user["w"])
    assert created.status_code == 201
    cid = created.json()["id"]

    listed = c.get("/api/v1/conversations")
    assert listed.status_code == 200 and [x["id"] for x in listed.json()] == [cid]

    detail = c.get(f"/api/v1/conversations/{cid}")
    assert detail.status_code == 200 and detail.json()["messages"] == []

    deleted = c.delete(f"/api/v1/conversations/{cid}", headers=user["w"])
    assert deleted.status_code == 204
    assert c.get(f"/api/v1/conversations/{cid}").status_code == 404


def test_message_write_and_read(db_session, user_factory):
    user = user_factory()
    c = user["client"]
    cid = c.post("/api/v1/conversations", json={}, headers=user["w"]).json()["id"]
    res = c.post(f"/api/v1/conversations/{cid}/messages", json={"content": "把数据库接通"}, headers=user["w"])
    assert res.status_code == 201
    body = res.json()
    assert body["message"]["role"] == "user"
    assert "未接入 AI 模型" in body["notice"]

    detail = c.get(f"/api/v1/conversations/{cid}").json()
    assert [m["content"] for m in detail["messages"]] == ["把数据库接通"]
    assert detail["title"] == "把数据库接通"

    stored = db_session.execute(select(Message).where(Message.conversation_id == cid)).scalars().all()
    assert len(stored) == 1


def test_user_data_isolation(user_factory):
    a = user_factory()
    b = user_factory()
    cid = a["client"].post("/api/v1/conversations", json={"title": "A 的私密对话"}, headers=a["w"]).json()["id"]
    a["client"].post(f"/api/v1/conversations/{cid}/messages", json={"content": "A 的内容"}, headers=a["w"])

    assert b["client"].get("/api/v1/conversations").json() == []
    assert b["client"].get(f"/api/v1/conversations/{cid}").status_code == 404
    assert b["client"].delete(f"/api/v1/conversations/{cid}", headers=b["w"]).status_code == 404
    assert b["client"].post(f"/api/v1/conversations/{cid}/messages", json={"content": "x"}, headers=b["w"]).status_code == 404
    assert a["client"].get(f"/api/v1/conversations/{cid}").status_code == 200


def test_delete_conversation_cascades_messages(db_session, user_factory):
    user = user_factory()
    c = user["client"]
    cid = c.post("/api/v1/conversations", json={}, headers=user["w"]).json()["id"]
    c.post(f"/api/v1/conversations/{cid}/messages", json={"content": "会一起被删"}, headers=user["w"])
    assert db_session.execute(select(Message).where(Message.conversation_id == cid)).scalars().all()

    assert c.delete(f"/api/v1/conversations/{cid}", headers=user["w"]).status_code == 204
    db_session.expire_all()
    assert db_session.execute(select(Message).where(Message.conversation_id == cid)).scalars().all() == []


def test_cors_restricted_origin(client):
    res = client.options("/api/v1/conversations", headers={
        "Origin": "http://evil.example.com",
        "Access-Control-Request-Method": "GET",
    })
    assert res.headers.get("access-control-allow-origin") in (None, "http://localhost:3000")


def test_health_endpoints(client):
    assert client.get("/health").json()["ok"] is True
    root = client.get("/api/v1").json()
    # 阶段标识跟主入口常量对齐，避免每次分支推进都要手改测试里的字面量
    assert root["stage"] == APP_STAGE
    assert root["version"] == APP_VERSION
