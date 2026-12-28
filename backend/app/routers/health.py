from fastapi import APIRouter
from sqlalchemy import func, select

from app.config import settings
from app.db import ping
from app.deps import DbSession
from app.models import Conversation, LoginThrottle, Message, SecurityEvent, User, UserDevice, UserSession
from app.schemas import DbHealth

router = APIRouter(tags=["health"])


@router.get("/health")
def health():
    return {"ok": True, "service": "yanai-api", "environment": settings.environment}


@router.get("/api/v1/health/db", response_model=DbHealth)
def db_health(db: DbSession):
    ok, error = ping(db)
    if not ok:
        return DbHealth(ok=False, database="postgresql", error=error)
    tables = {
        "users": db.execute(select(func.count()).select_from(User)).scalar_one(),
        "conversations": db.execute(select(func.count()).select_from(Conversation)).scalar_one(),
        "messages": db.execute(select(func.count()).select_from(Message)).scalar_one(),
        "user_devices": db.execute(select(func.count()).select_from(UserDevice)).scalar_one(),
        "user_sessions": db.execute(select(func.count()).select_from(UserSession)).scalar_one(),
        "login_throttle": db.execute(select(func.count()).select_from(LoginThrottle)).scalar_one(),
        "security_events": db.execute(select(func.count()).select_from(SecurityEvent)).scalar_one(),
    }
    return DbHealth(ok=True, database="postgresql", tables=tables)
