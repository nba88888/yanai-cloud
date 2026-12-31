import os
import subprocess
import tempfile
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
# 上传类文件目录隔离到临时目录：用例之间不互相污染，也不会动到真实 storage/
os.environ.setdefault("KNOWLEDGE_STORAGE_ROOT", tempfile.mkdtemp(prefix="yanai-kb-test-"))
os.environ.setdefault("WALLPAPER_STORAGE_ROOT", tempfile.mkdtemp(prefix="yanai-wall-test-"))

BACKEND_DIR = Path(__file__).resolve().parent.parent

ALL_TABLES = (
    "users, conversations, messages, user_devices, user_sessions, login_throttle, security_events, "
    "model_usage, memories, memory_settings, memory_audit, knowledge_files, knowledge_chunks, user_preferences, "
    "device_pair_codes, device_agents, device_tasks, sources, evidence, answer_claims, "
    "email_login_codes, email_magic_links, device_transfer_requests, "
    "fitness_profiles, fitness_measurements, fitness_plans, fitness_sessions, "
    "fitness_set_logs, fitness_meals, fitness_nutrition_targets, fitness_share_tokens, "
    "fitness_health_samples"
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


RESET_LOCK_TIMEOUT = "15s"


def reset_database(conn) -> None:
    """清空业务表。

    TRUNCATE 需要 ACCESS EXCLUSIVE 锁：只要库里还残留一条"idle in transaction"的连接
    （例如某个流式用例中途放弃读流，请求作用域的会话没被释放），TRUNCATE 就会无限期等锁，
    整套测试卡死。这里先清掉这类残留连接，再给 TRUNCATE 设置锁超时，让它要么成功要么
    快速报错，而不是静默挂起。
    """
    conn.execute(text(f"SET lock_timeout = '{RESET_LOCK_TIMEOUT}'"))
    conn.execute(
        text(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = current_database() AND pid <> pg_backend_pid() "
            "AND state IN ('idle in transaction', 'idle in transaction (aborted)')"
        )
    )
    conn.execute(text(f"TRUNCATE {ALL_TABLES} RESTART IDENTITY CASCADE"))


@pytest.fixture(autouse=True)
def clean_tables(engine):
    with engine.begin() as conn:
        reset_database(conn)
    yield


@pytest.fixture(autouse=True)
def clean_upload_dirs():
    """上传目录（知识库文件、壁纸）每次用例前清空：目录已隔离到临时目录，避免上一次运行/上一个用例的残留干扰断言。"""
    import shutil

    from app.knowledge import storage
    from app.routers.preferences import WALLPAPER_DIR

    storage.ensure_root()
    for d in [p for p in storage.ROOT.iterdir() if p.is_dir()]:
        shutil.rmtree(d, ignore_errors=True)
    WALLPAPER_DIR.mkdir(parents=True, exist_ok=True)
    for d in [p for p in WALLPAPER_DIR.iterdir() if p.is_dir()]:
        shutil.rmtree(d, ignore_errors=True)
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
