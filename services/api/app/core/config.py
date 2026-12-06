from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "general-survivor-api"
    database_url: str = "sqlite:///./survivor_f3.db"
    jwt_secret: str = "dev-only-change-me"
    jwt_expire_hours: int = 24 * 14
    # 留空则微信 code2session 走开发态假登录
    wechat_appid: str = ""
    wechat_secret: str = ""
    # 逗号分隔；生产设为 GitHub Pages 源，例如 https://user.github.io
    cors_origins: str = (
        "http://127.0.0.1:5174,http://localhost:5174,"
        "http://127.0.0.1:5173,http://localhost:5173"
    )
    # 独立 Web 管理台登录（开发默认；生产务必改）
    admin_username: str = "admin"
    admin_password: str = "admin"
    live_sync_enabled: bool = True
    live_poll_seconds: int = 30


@lru_cache
def get_settings() -> Settings:
    return Settings()
