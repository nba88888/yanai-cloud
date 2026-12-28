from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "YanAI API"
    environment: str = "development"
    # 数据库密码只允许来自环境变量 / .env，不写死在代码里
    database_url: str = "postgresql+psycopg://yanai:change_this_local_password@localhost:5432/yanai"
    cors_origins: str = "http://localhost:3000"
    # 生产环境必须通过环境变量覆盖
    secret_key: str = "dev-only-insecure-key-change-me"
    access_token_expire_minutes: int = 10080  # 7 天
    password_min_length: int = 8

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]


settings = Settings()
