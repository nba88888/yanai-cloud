import logging
import secrets

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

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

    # 邮箱验证码 / 登录链接
    email_code_ttl_seconds: int = 600
    email_link_ttl_seconds: int = 900
    email_code_max_attempts: int = 5
    email_send_window_minutes: int = 15
    email_send_max_per_window: int = 5
    # 邮件通道：留空则生产环境拒绝发信（不伪造成功），开发环境走控制台
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_starttls: bool = True
    # 对外 Web 访问基地址（环境变量 PUBLIC_WEB_URL）：如 https://<你的盐AI域名> 或统一入口 https://<域名>/yanai。
    # 不配置时回退到 MAGIC_LINK_BASE_URL 或本地开发地址；生产环境登录链接强制 https。
    public_web_url: str = ""
    magic_link_base_url: str = ""
    # Cookie 作用域：默认留空 = host-only（只发给当前主机，绝不发给同主域的兄弟子域如 kf.*）。
    # 不要把 COOKIE_DOMAIN 设为 .xiaobei.wang 这类共享主域，否则盐AI Cookie 会被浏览器带往小贝站点。
    cookie_domain: str = ""
    cookie_path: str = "/"
    # 创始人一次性初始化口令：只能从环境变量提供，代码里不留默认值；未配置则接口返回 503
    # 设备迁移的安全阈值（与登录节流分开计数，互不影响）
    transfer_claim_max_attempts: int = 5          # 单个口令允许的错误认领次数
    transfer_claim_ip_max_failures: int = 10      # 同一 IP 在窗口内允许的错误认领次数
    transfer_preview_ip_max_failures: int = 20    # 同一 IP 的口令探测次数（防枚举）
    transfer_throttle_window_minutes: int = 10
    transfer_throttle_lock_minutes: int = 10
    founder_init_token: str = Field(default="", validation_alias=AliasChoices("YANAI_FOUNDER_INIT_TOKEN", "FOUNDER_INIT_TOKEN"))
    # YAN FITNESS 视觉能力：默认关闭。只有用户/管理员自行配置了免费视觉模型才启用，
    # 不内置任何付费密钥，也不会在未配置时偷偷调用任何外部服务。
    fitness_vision_api_key: str = Field(default="", validation_alias=AliasChoices("YANFITNESS_VISION_API_KEY", "FITNESS_VISION_API_KEY"))
    fitness_vision_base_url: str = "https://open.bigmodel.cn/api/paas/v4"
    fitness_vision_model: str = "glm-4v-flash"
    fitness_vision_timeout_seconds: int = 30
    fitness_health_import_max_mb: int = 60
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

    @field_validator("cookie_domain")
    @classmethod
    def _check_cookie_domain(cls, value: str) -> str:
        clean = (value or "").strip()
        if any(ch in clean for ch in (";", " ", "/", "\n", "\t")):
            raise ValueError("COOKIE_DOMAIN 格式不合法")
        return clean

    @field_validator("cookie_path")
    @classmethod
    def _check_cookie_path(cls, value: str) -> str:
        clean = (value or "/").strip() or "/"
        if not clean.startswith("/") or any(ch in clean for ch in (";", " ", "\n", "\t")):
            raise ValueError("COOKIE_PATH 必须以 / 开头且不含分号或空白")
        return clean

    @field_validator("public_web_url", "magic_link_base_url")
    @classmethod
    def _strip_url_slash(cls, value: str) -> str:
        return (value or "").strip().rstrip("/")

    @property
    def effective_magic_link_base_url(self) -> str:
        """登录链接基地址：显式 MAGIC_LINK_BASE_URL > PUBLIC_WEB_URL + /auth/link > 本地开发默认。"""
        if self.magic_link_base_url:
            return self.magic_link_base_url
        if self.public_web_url:
            return f"{self.public_web_url}/auth/link"
        return "https://app.yanai.local/auth/link"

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
