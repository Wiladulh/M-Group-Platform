"""Production guard: default secrets are refused when APP_ENV=production (P18-b)."""

import base64
import logging
import secrets

import pytest
from app.config import DEFAULT_ADMIN_PASSWORD, DEFAULT_PIN_PEPPER, ProductionConfigError, Settings

VALID_KEY = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()


def _settings(**overrides) -> Settings:
    base = {"data_key": VALID_KEY, "admin_password": "a-real-password-123", "pin_pepper": "x" * 32}
    base.update(overrides)
    return Settings(_env_file=None, **base)


def test_development_allows_default_secrets() -> None:
    s = _settings(
        app_env="development", admin_password=DEFAULT_ADMIN_PASSWORD, pin_pepper=DEFAULT_PIN_PEPPER
    )
    assert s.admin_password.get_secret_value() == DEFAULT_ADMIN_PASSWORD


def test_production_refuses_default_admin_password() -> None:
    with pytest.raises(ProductionConfigError, match="ADMIN_PASSWORD"):
        _settings(app_env="production", admin_password=DEFAULT_ADMIN_PASSWORD)


def test_production_refuses_default_pin_pepper() -> None:
    with pytest.raises(ProductionConfigError, match="PIN_PEPPER"):
        _settings(app_env="production", pin_pepper=DEFAULT_PIN_PEPPER)


def test_production_accepts_real_secrets() -> None:
    s = _settings(app_env="Production")
    assert s.app_env == "Production"


def test_guard_error_does_not_echo_secrets() -> None:
    with pytest.raises(ProductionConfigError) as exc:
        _settings(app_env="production", admin_password=DEFAULT_ADMIN_PASSWORD)
    assert VALID_KEY not in str(exc.value)
    assert VALID_KEY[:8] not in str(exc.value)


def test_production_warns_when_secure_cookies_disabled(caplog) -> None:
    with caplog.at_level(logging.WARNING, logger="app.config"):
        _settings(app_env="production", secure_cookies=False)
    assert any("SECURE_COOKIES=false" in r.getMessage() for r in caplog.records)


def test_production_with_secure_cookies_does_not_warn(caplog) -> None:
    with caplog.at_level(logging.WARNING, logger="app.config"):
        _settings(app_env="production", secure_cookies=True)
    assert not any("SECURE_COOKIES" in r.getMessage() for r in caplog.records)
