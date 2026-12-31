import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.auth_cookies import CSRFMiddleware
from app.config import settings
from app.fitness import router as fitness_router
from app.db import SessionLocal, ping
from app.routers import (
    device_transfer as device_transfer_router,
    founder as founder_router,
    account,
    agent as agent_router,
    auth,
    chat,
    conversations,
    devices as devices_router,
    health,
    knowledge,
    memory,
    preferences,
    models as models_router,
    sessions as sessions_router,
    sources as sources_router,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("yanai")

app = FastAPI(title=settings.app_name, version="0.9.0")

# CORS 只放行配置里明确列出的来源，不使用 *
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Device-Name", "X-Device-Platform", "X-CSRF-Token"],
)

app.include_router(health.router)
app.add_middleware(CSRFMiddleware)  # 写操作双提交校验，必须加在各路由之前
app.include_router(auth.router)
app.include_router(sessions_router.router)
app.include_router(models_router.router)
app.include_router(chat.router)
app.include_router(memory.router)
app.include_router(conversations.router)
app.include_router(knowledge.router)
app.include_router(preferences.router)
app.include_router(devices_router.router)
app.include_router(agent_router.router)
app.include_router(sources_router.router)
app.include_router(founder_router.router)
app.include_router(device_transfer_router.router)
app.include_router(fitness_router.router)
app.include_router(account.router)


@app.get("/api/v1")
def api_root():
    return {"name": "盐AI", "version": "0.9.0", "stage": "phase9-free-models", "auth": "httpOnly-cookie"}


@app.on_event("startup")
def warn_production_config() -> None:
    if settings.is_production:
        logger.info("生产模式：SECRET_KEY 校验通过，Cookie 强制 Secure")
    else:
        logger.warning("开发模式：Cookie 未强制 Secure（部署生产请设置 ENVIRONMENT=production）")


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
