from collections.abc import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings

engine = create_engine(settings.database_url, pool_pre_ping=True, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ping(db: Session) -> tuple[bool, str | None]:
    """真实的连接检测：执行 SELECT 1，失败时返回原因而不是抛 500。"""
    try:
        value = db.execute(text("SELECT 1")).scalar_one()
        return value == 1, None
    except Exception as exc:  # noqa: BLE001 - 需要把原因回给前端
        return False, str(exc)
