import os
import subprocess
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://yanai:change_this_local_password@127.0.0.1:5432/yanai_test",
)
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ.setdefault("SECRET_KEY", "test-secret-key-0123456789abcdef0123456789abcdef")

BACKEND_DIR = Path(__file__).resolve().parent.parent

ALL_TABLES = (
    "users, conversations, messages, user_devices, user_sessions, login_throttle, security_events, "
    "model_usage, memories, memory_settings, memory_audit, knowledge_files, knowledge_chunks, user_preferences"
)


@pytest.fixture(scope="session", autouse=True)
def apply_migrations():
    """用 Alembic 在测试库上真实执行迁移，而不是 create_all 绕过迁移。"""
    env = {**os.environ, "DATABASE_URL": TEST_DATABASE_URL}
    subprocess.run(["alembic", "downgrade", "base"], cwd=BACKEND_DIR, env=env, check=True,
                   capture_output=True)
    result = subprocess.run(["alembic", "upgrade", "head"], cwd=BACKEND_DIR, env=env,
                            check=True, capture_output=True, text=True)
    assert "Running upgrade" in result.stderr, result.stderr
    yield


@pytest.fixture(scope="session")
def engine(apply_migrations):
    eng = create_engine(TEST_DATABASE_URL, pool_pre_ping=True, future=True)
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def clean_tables(engine):
    import time as _time

    for attempt in range(3):
        try:
            with engine.begin() as conn:
                conn.execute(text("SET LOCAL lock_timeout = '10s'"))
                conn.execute(text(f"TRUNCATE {ALL_TABLES} RESTART IDENTITY CASCADE"))
            break
        except Exception:
            # 有残留事务占锁：先弃用旧连接池，再清掉本库其它空闲事务连接，最后全新连接重试
            engine.dispose()
            with engine.begin() as conn:
                conn.execute(text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND pid <> pg_backend_pid() "
                    "AND state IN ('idle in transaction', 'idle in transaction (aborted)')"
                ))
            engine.dispose()
            _time.sleep(1)
            if attempt == 2:
                raise
    yield


@pytest.fixture()
def db_session(engine):
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client_factory(engine):
    """每个 TestClient 有独立 cookie 罐，用来模拟不同设备。"""
    from app.db import get_db
    from app.main import app

    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    clients = []

    def override_get_db():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db

    def make() -> TestClient:
        c = TestClient(app)
        c.__enter__()
        clients.append(c)
        return c

    yield make
    for c in clients:
        c.__exit__(None, None, None)
    app.dependency_overrides.clear()


@pytest.fixture()
def client(client_factory):
    return client_factory()


@pytest.fixture()
def user_factory(client_factory):
    counter = {"n": 0}

    def make(password: str = "yanai2026pass", device: str | None = None, platform: str | None = None):
        counter["n"] += 1
        email = f"user{counter['n']}@example.com"
        c = client_factory()
        headers = {}
        if device:
            # 中文设备名必须 URL 编码（HTTP 头只能 latin-1）
            headers["X-Device-Name"] = quote(device)
        if platform:
            headers["X-Device-Platform"] = platform
        res = c.post(
            "/api/v1/auth/register",
            json={"email": email, "password": password, "display_name": f"用户{counter['n']}"},
            headers=headers,
        )
        assert res.status_code == 201, res.text
        data = res.json()
        return {
            "email": email,
            "password": password,
            "id": data["user"]["id"],
            "session_id": data["session_id"],
            "csrf": data["csrf_token"],
            "client": c,
            "w": {"X-CSRF-Token": data["csrf_token"]},
        }

    return make
