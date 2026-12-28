import os
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://yanai:change_this_local_password@127.0.0.1:5432/yanai_test",
)
# 必须在导入 app.* 之前设置，让 settings 读到测试库
os.environ["DATABASE_URL"] = TEST_DATABASE_URL

BACKEND_DIR = Path(__file__).resolve().parent.parent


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
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE users, conversations, messages, user_devices RESTART IDENTITY CASCADE"))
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
def client(engine):
    from app.db import get_db
    from app.main import app

    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    def override_get_db():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def user_factory(client):
    counter = {"n": 0}

    def make(password: str = "yanai2026pass", device: str | None = None):
        counter["n"] += 1
        email = f"user{counter['n']}@example.com"
        headers = {"X-Device-Name": device} if device else {}
        res = client.post("/api/v1/auth/register",
                          json={"email": email, "password": password, "display_name": f"用户{counter['n']}"},
                          headers=headers)
        assert res.status_code == 201, res.text
        data = res.json()
        return {
            "email": email,
            "password": password,
            "token": data["access_token"],
            "headers": {"Authorization": f"Bearer {data['access_token']}"},
            "id": data["user"]["id"],
        }

    return make
