"""应用核心配置（基于 pydantic-settings 从环境变量 / .env 加载）。"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["development", "test", "production"] = "development"
    app_name: str = "四川省评估院本科论文抽检系统"
    app_version: str = "0.1.0"
    debug: bool = True

    database_url: str = Field(
        default="mysql+pymysql://thesis_app:thesis_dev_123456@127.0.0.1:3306/thesis_spotcheck?charset=utf8mb4"
    )

    # JWT 与加密配置
    jwt_secret_key: str = "dev-jwt-secret-change-in-production-32bytes-min"
    jwt_algorithm: str = "HS256"
    jwt_access_expire_minutes: int = 120
    jwt_refresh_expire_hours: int = 8
    jwt_remember_refresh_days: int = 7
    data_encryption_key: str = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="
    hash_pepper: str = "dev-hash-pepper-change-in-production"

    # 验证码服务配置
    verification_provider: Literal["mock", "sms_smtp"] = "mock"
    mock_verification_code: str = "123456"

    # 文件存储配置
    storage_backend: Literal["local"] = "local"
    storage_root: str = str(PROJECT_ROOT / "data" / "uploads")
    max_upload_size_mb: int = 50

    # 邮件（SMTP）通知网关配置
    smtp_host: str = ""
    smtp_port: int = 465
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_use_tls: bool = True
    smtp_use_ssl: bool = True

    # 短信（HTTP）通知网关配置: mock 仅开发/测试日志模拟；http 走真实网关；none 表示不可用
    sms_provider: Literal["mock", "http", "none"] = "mock"
    sms_api_url: str = ""
    sms_api_key: str = ""
    sms_sign_name: str = "四川省教育评估院"
    sms_timeout_seconds: int = 10

    # CORS
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()
