# Test-only configuration. Generate an isolated encryption key for each pytest run.
import base64
import os
import secrets

import fastapi.testclient
import pytest

# Set this while conftest is imported, before test modules import application settings.
# setdefault preserves an explicitly supplied key for specialized test runs.
os.environ.setdefault(
    "DATA_KEY",
    base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
)
# App lifespan loops run their first pass immediately and share the test DB connection
# (StaticPool) with test bodies. Tests that need them set the flag back to true.
os.environ["BACKGROUND_LOOPS_ENABLED"] = "false"


@pytest.fixture(autouse=True)
def _fresh_settings_cache():
    # get_settings() is cached. Clear it around every test so env changes made with
    # monkeypatch take effect, instead of bypassing the cache in production code.
    from app.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(scope="session")
def client():
    # Import lazily so missing env vars surface as test failures, not
    # collection errors.
    from app.main import app

    with fastapi.testclient.TestClient(app) as test_client:
        yield test_client
