"""Application settings loaded from environment variables or a local .env file."""

import base64
import binascii
import logging
from functools import lru_cache

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)


class ProductionConfigError(RuntimeError):
    """Raised for unsafe production configuration.

    This is deliberately not a ValueError. Pydantic wraps ValueError in ValidationError and
    echoes the whole input, which would print DATA_KEY into logs. Other exceptions propagate as-is.
    """


# Konstanta default development; ditolak saat APP_ENV=production.
DEFAULT_ADMIN_PASSWORD = "local-dev-change-this-password"  # nosec B105
# Konstanta default development; ditolak saat APP_ENV=production.
DEFAULT_PIN_PEPPER = "local-development-pin-pepper-change-me"  # nosec B105


class Settings(BaseSettings):
    """Runtime configuration for the M-Group server."""

    admin_username: str = "admin"
    admin_password: SecretStr = SecretStr(DEFAULT_ADMIN_PASSWORD)
    data_key: SecretStr = SecretStr("CHANGE_ME_BASE64_OF_32_RANDOM_BYTES")
    pin_pepper: SecretStr = SecretStr(DEFAULT_PIN_PEPPER)
    app_env: str = "development"  # set APP_ENV=production on real deployments
    app_version: str = "1.3.0"
    enable_api_docs: bool = True
    alert_webhook_url: str = ""
    # Alamat server yang dimasukkan ke berkas kredensial (P-01). Kosong = alamat
    # tempat WebUI ini dibuka. Isi dengan domain tetap di produksi.
    public_server_url: str = ""
    public_server_url_fallback: str = ""
    database_url: str = "sqlite:///./mgroup.db"
    media_dir: str = "./media"

    session_cookie_name: str = "mg_admin_session"
    session_idle_minutes: int = 1440
    secure_cookies: bool = False
    # Dimatikan di pytest (tests/conftest.py): loop latar memakai koneksi DB yang sama dengan tes.
    background_loops_enabled: bool = True
    login_rate_limit_attempts: int = 5
    login_rate_limit_window_minutes: int = 15

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    @model_validator(mode="after")
    def refuse_default_secrets_in_production(self) -> "Settings":
        """Refuse to start in production with the development placeholders for admin or PIN secrets."""
        if self.app_env.lower() != "production":
            return self
        if self.admin_password.get_secret_value() == DEFAULT_ADMIN_PASSWORD:
            raise ProductionConfigError(
                "ADMIN_PASSWORD masih nilai default; ganti sebelum APP_ENV=production"
            )
        if self.pin_pepper.get_secret_value() == DEFAULT_PIN_PEPPER:
            raise ProductionConfigError(
                "PIN_PEPPER masih nilai default; ganti sebelum APP_ENV=production"
            )
        if not self.secure_cookies:
            logger.warning(
                "SECURE_COOKIES=false di APP_ENV=production; cookie sesi admin tanpa flag Secure. "
                "Set SECURE_COOKIES=true jika akses lewat HTTPS."
            )
        return self

    @field_validator("data_key")
    @classmethod
    def validate_data_key(cls, value: SecretStr) -> SecretStr:
        """Require standard or URL-safe Base64 encoding of exactly 32 bytes."""
        encoded = value.get_secret_value()
        normalized = encoded.translate(str.maketrans("-_", "+/"))
        try:
            decoded = base64.b64decode(normalized, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("DATA_KEY must be valid base64") from exc
        if len(decoded) != 32:
            raise ValueError("DATA_KEY must decode to exactly 32 bytes")
        if not any(decoded):
            raise ValueError("DATA_KEY tidak boleh seluruhnya nol")
        return value


@lru_cache
def get_settings() -> Settings:
    """Return the cached application settings."""
    return Settings()
