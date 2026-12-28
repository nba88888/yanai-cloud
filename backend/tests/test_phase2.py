from sqlalchemy import select, text

from app.models import Conversation, Message, User


def test_db_health_reports_real_tables(client):
    res = client.get("/api/v1/health/db")
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert set(body["tables"]) == {"users", "conversations", "messages", "user_devices"}


def test_migration_created_expected_schema(engine):
    with engine.connect() as conn:
        tables = {r[0] for r in conn.execute(
            text("select tablename from pg_tables where schemaname='public'")
        )}
        assert {"users", "conversations", "messages", "user_devices", "alembic_version"} <= tables
        version = conn.execute(text("select version_num from alembic_version")).scalar_one()
        assert version


def test_password_is_hashed_not_plaintext(client, db_session, user_factory):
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
    assert ok.status_code == 200 and ok.json()["access_token"]
    bad = client.post("/api/v1/auth/login", json={"email": user["email"], "password": "wrong-password"})
    assert bad.status_code == 401
    # 不存在的邮箱不能暴露为 404
    ghost = client.post("/api/v1/auth/login", json={"email": "nobody@example.com", "password": "whatever1"})
    assert ghost.status_code == 401


def test_login_records_device(client, db_session, user_factory):
    from urllib.parse import quote

    # 中文设备名必须 URL 编码（HTTP 头只能 latin-1）
    user = user_factory(device=quote("Windows 桌面端"))
    res = client.post("/api/v1/auth/login",
                      json={"email": user["email"], "password": user["password"]},
                      headers={"X-Device-Name": quote("iPhone 15 手机")})
    assert res.status_code == 200
    rows = db_session.execute(text(
        "select device_name from user_devices where user_id = :uid order by device_name"
    ), {"uid": user["id"]}).scalars().all()
    assert set(rows) == {"Windows 桌面端", "iPhone 15 手机"}


def test_conversations_require_auth(client):
    assert client.get("/api/v1/conversations").status_code == 401
    assert client.post("/api/v1/conversations", json={}).status_code == 401
    assert client.get("/api/v1/conversations/1").status_code == 401
    assert client.delete("/api/v1/conversations/1").status_code == 401
    assert client.post("/api/v1/conversations/1/messages", json={"content": "hi"}).status_code == 401


def test_invalid_token_rejected(client):
    res = client.get("/api/v1/conversations", headers={"Authorization": "Bearer not-a-real-token"})
    assert res.status_code == 401


def test_conversation_crud(client, user_factory):
    user = user_factory()
    created = client.post("/api/v1/conversations", json={"title": "第二个阶段"}, headers=user["headers"])
    assert created.status_code == 201
    cid = created.json()["id"]

    listed = client.get("/api/v1/conversations", headers=user["headers"])
    assert listed.status_code == 200 and [c["id"] for c in listed.json()] == [cid]

    detail = client.get(f"/api/v1/conversations/{cid}", headers=user["headers"])
    assert detail.status_code == 200 and detail.json()["messages"] == []

    deleted = client.delete(f"/api/v1/conversations/{cid}", headers=user["headers"])
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/conversations/{cid}", headers=user["headers"]).status_code == 404


def test_message_write_and_read(client, db_session, user_factory):
    user = user_factory()
    cid = client.post("/api/v1/conversations", json={}, headers=user["headers"]).json()["id"]
    res = client.post(f"/api/v1/conversations/{cid}/messages", json={"content": "把数据库接通"}, headers=user["headers"])
    assert res.status_code == 201
    body = res.json()
    assert body["message"]["role"] == "user"
    assert "未接入 AI 模型" in body["notice"]

    detail = client.get(f"/api/v1/conversations/{cid}", headers=user["headers"]).json()
    assert [m["content"] for m in detail["messages"]] == ["把数据库接通"]
    assert detail["title"] == "把数据库接通"  # 首条消息自动成为标题

    stored = db_session.execute(select(Message).where(Message.conversation_id == cid)).scalars().all()
    assert len(stored) == 1


def test_user_data_isolation(client, db_session, user_factory):
    a = user_factory()
    b = user_factory()
    cid = client.post("/api/v1/conversations", json={"title": "A 的私密对话"}, headers=a["headers"]).json()["id"]
    client.post(f"/api/v1/conversations/{cid}/messages", json={"content": "A 的内容"}, headers=a["headers"])

    assert client.get("/api/v1/conversations", headers=b["headers"]).json() == []
    assert client.get(f"/api/v1/conversations/{cid}", headers=b["headers"]).status_code == 404
    assert client.delete(f"/api/v1/conversations/{cid}", headers=b["headers"]).status_code == 404
    assert client.post(f"/api/v1/conversations/{cid}/messages", json={"content": "x"}, headers=b["headers"]).status_code == 404
    # A 的数据没有被 B 的越权操作影响
    assert client.get(f"/api/v1/conversations/{cid}", headers=a["headers"]).status_code == 200


def test_delete_conversation_cascades_messages(client, db_session, user_factory):
    user = user_factory()
    cid = client.post("/api/v1/conversations", json={}, headers=user["headers"]).json()["id"]
    client.post(f"/api/v1/conversations/{cid}/messages", json={"content": "会一起被删"}, headers=user["headers"])
    assert db_session.execute(select(Message).where(Message.conversation_id == cid)).scalars().all()

    assert client.delete(f"/api/v1/conversations/{cid}", headers=user["headers"]).status_code == 204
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
    assert client.get("/api/v1").json()["stage"] == "phase2-postgres-foundation"
