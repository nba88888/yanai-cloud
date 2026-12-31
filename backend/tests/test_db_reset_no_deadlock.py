"""测试库清理的回归用例：残留的 idle-in-transaction 连接不得让 TRUNCATE 无限期挂起。

背景：CI 与本地都出现过整套 pytest 在第 30 个用例附近长时间无输出。根因是某个流式用例
放弃读流后，请求作用域的数据库会话停留在 "idle in transaction" 并持有锁，后续
clean_tables 的 TRUNCATE 需要 ACCESS EXCLUSIVE 锁，于是永久等待。
"""

import contextlib
import threading

import pytest
from sqlalchemy import create_engine, text

from tests.conftest import reset_database


@pytest.fixture()
def stray_connection(engine):
    """模拟泄漏：一条打开事务但从不提交/回滚的连接，并持有某张表的锁。"""
    conn = engine.connect()
    conn.execute(text("SELECT count(*) FROM users"))
    yield conn
    with contextlib.suppress(Exception):
        conn.rollback()
    with contextlib.suppress(Exception):
        conn.close()


def test_reset_database_survives_stray_idle_transaction(engine, stray_connection):
    done = threading.Event()
    errors: list[BaseException] = []

    def reset() -> None:
        try:
            with engine.begin() as conn:
                reset_database(conn)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            done.set()

    worker = threading.Thread(target=reset, daemon=True)
    worker.start()
    finished = done.wait(timeout=60)

    assert finished, "清库操作被残留连接阻塞超过 60s：TRUNCATE 等锁问题又出现了"
    assert errors == [], errors
