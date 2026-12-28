from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    app_name: str = "YanAI API"
    environment: str = "development"
    database_url: str = "postgresql+psycopg://yanai:change_this_local_password@localhost:5432/yanai"
    cors_origins: str = "http://localhost:3000"
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()
