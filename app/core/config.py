"""Pydantic Settings — secrets from env; safe defaults for non-secret ops fields."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = Field(default="KRTime", alias="APP_NAME")
    app_env: str = Field(default="production", alias="APP_ENV")
    app_version: str = Field(default="0.1.0", alias="APP_VERSION")
    default_timezone: str = Field(default="Asia/Kolkata", alias="DEFAULT_TIMEZONE")
    default_currency: str = Field(default="INR", alias="DEFAULT_CURRENCY")
    default_locale: str = Field(default="en", alias="DEFAULT_LOCALE")

    api_public_url: str = Field(alias="API_PUBLIC_URL")
    web_public_url: str = Field(
        default="https://attendance.krwebsolution.com",
        alias="WEB_PUBLIC_URL",
    )
    cors_origins: str = Field(alias="CORS_ORIGINS")

    database_url: str = Field(alias="DATABASE_URL")
    valkey_url: str = Field(alias="VALKEY_URL")

    jwt_secret: str = Field(alias="JWT_SECRET")
    jwt_access_token_minutes: int = Field(default=10, alias="JWT_ACCESS_TOKEN_MINUTES")
    jwt_algorithm: str = Field(default="HS256", alias="JWT_ALGORITHM")
    refresh_cookie_name: str = Field(default="krtime_refresh", alias="REFRESH_COOKIE_NAME")
    access_cookie_name: str = Field(default="krtime_access", alias="ACCESS_COOKIE_NAME")
    refresh_cookie_secure: bool = Field(default=True, alias="REFRESH_COOKIE_SECURE")
    refresh_cookie_samesite: str = Field(default="lax", alias="REFRESH_COOKIE_SAMESITE")
    refresh_token_days: int = Field(default=14, alias="JWT_REFRESH_TOKEN_DAYS")

    data_encryption_key: str = Field(alias="DATA_ENCRYPTION_KEY")
    storage_path: str = Field(default="/data/storage", alias="STORAGE_PATH")
    min_app_version: str = Field(default="0.1.0", alias="MIN_APP_VERSION")

    bootstrap_admin_email: str = Field(default="", alias="BOOTSTRAP_ADMIN_EMAIL")
    bootstrap_admin_password: str = Field(default="", alias="BOOTSTRAP_ADMIN_PASSWORD")
    bootstrap_admin_name: str = Field(default="KRTime Admin", alias="BOOTSTRAP_ADMIN_NAME")
    bootstrap_org_name: str = Field(default="KR Web Solution", alias="BOOTSTRAP_ORG_NAME")
    bootstrap_org_code: str = Field(default="KRWS", alias="BOOTSTRAP_ORG_CODE")

    api_host: str = Field(default="0.0.0.0", alias="API_HOST")
    api_port: int = Field(default=8000, alias="API_PORT")

    metrics_token: str = Field(default="", alias="METRICS_TOKEN")
    billing_webhook_secret: str = Field(default="", alias="BILLING_WEBHOOK_SECRET")

    # Optional FCM — prefer FCM_CREDENTIALS_FILE in Dokploy (inline JSON often breaks env parsing).
    fcm_project_id: str = Field(default="", alias="FCM_PROJECT_ID")
    fcm_credentials_json: str = Field(default="", alias="FCM_CREDENTIALS_JSON")
    fcm_credentials_file: str = Field(default="", alias="FCM_CREDENTIALS_FILE")

    smtp_host: str = Field(default="", alias="SMTP_HOST")
    smtp_port: int = Field(default=587, alias="SMTP_PORT")
    smtp_user: str = Field(default="", alias="SMTP_USER")
    smtp_password: str = Field(default="", alias="SMTP_PASSWORD")
    smtp_from: str = Field(default="noreply@example.com", alias="SMTP_FROM")
    smtp_tls: bool = Field(default=True, alias="SMTP_TLS")

    retention_presence_days: int = Field(default=60, alias="RETENTION_PRESENCE_DAYS")
    retention_attempts_days: int = Field(default=180, alias="RETENTION_ATTEMPTS_DAYS")

    s3_endpoint_url: str = Field(default="", alias="S3_ENDPOINT_URL")
    s3_access_key: str = Field(default="", alias="S3_ACCESS_KEY")
    s3_secret_key: str = Field(default="", alias="S3_SECRET_KEY")
    s3_bucket: str = Field(default="", alias="S3_BUCKET")
    s3_region: str = Field(default="auto", alias="S3_REGION")

    @model_validator(mode="after")
    def _load_fcm_credentials_file(self) -> Settings:
        if self.fcm_credentials_json.strip():
            return self
        path = self.fcm_credentials_file.strip()
        if not path:
            return self
        p = Path(path)
        if p.is_file():
            object.__setattr__(
                self, "fcm_credentials_json", p.read_text(encoding="utf-8").strip()
            )
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host.strip())

    @property
    def s3_configured(self) -> bool:
        return bool(
            self.s3_endpoint_url.strip()
            and self.s3_access_key.strip()
            and self.s3_secret_key.strip()
            and self.s3_bucket.strip()
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
