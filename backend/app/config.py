import logging
import secrets

from dotenv import load_dotenv
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 厂商 Key 由 app.llm.client.api_key_for 直接读 os.environ，因此 .env 必须先注入进程环境；
# 已存在的真实环境变量优先级更高（load_dotenv 默认不覆盖），不会把部署注入的值改掉。
load_dotenv()

logger = logging.getLogger("yanai.config")

DEFAULT_INSECURE_KEY = "dev-only-insecure-key-change-me"


class Settings(BaseSettings):
    app_name: str = "YanAI API"
    environment: str = "development"
    database_url: str = "postgresql+psycopg://yanai:change_this_local_password@localhost:5432/yanai"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    secret_key: str = ""
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 30
    max_active_sessions: int = 5
    password_min_length: int = 8
    login_max_failures: int = 5
    login_lock_minutes: int = 5
    cookie_secure: bool | None = None  # 默认按 environment 自动判断

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @field_validator("secret_key")
    @classmethod
    def _check_secret(cls, value: str) -> str:
        env = __import__("os").environ.get("ENVIRONMENT", "development").lower()
        is_weak = not value or value == DEFAULT_INSECURE_KEY or len(value) < 32
        if is_weak:
            if env == "production":
                # 生产环境缺少安全密钥必须拒绝启动
                raise ValueError("生产环境必须配置至少 32 字符的随机 SECRET_KEY")
            generated = secrets.token_hex(32)
            logger.warning("未配置 SECRET_KEY，开发环境已生成临时密钥；重启后旧令牌会失效")
            return generated
        return value

    @property
    def is_production(self) -> bool:
        return self.environment.lower() == "production"

    @property
    def secure_cookies(self) -> bool:
        return self.cookie_secure if self.cookie_secure is not None else self.is_production

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]


settings = Settings()
