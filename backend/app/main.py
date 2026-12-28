import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.db import SessionLocal, ping
from app.routers import auth, conversations, health

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("yanai")

app = FastAPI(title=settings.app_name, version="0.2.0")

# CORS 只放行配置里明确列出的来源，不使用 *
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Device-Name"],
)

app.include_router(health.router)
app.include_router(auth.router)
app.include_router(conversations.router)


@app.get("/api/v1")
def api_root():
    return {"name": "盐AI", "version": "0.2.0", "stage": "phase2-postgres-foundation"}


@app.on_event("startup")
def check_database() -> None:
    """启动时做一次真实连接检测；失败只告警，不阻止服务启动（便于前端展示错误）。"""
    db = SessionLocal()
    try:
        ok, error = ping(db)
        if ok:
            logger.info("数据库连接正常")
        else:
            logger.error("数据库连接失败：%s", error)
    finally:
        db.close()
