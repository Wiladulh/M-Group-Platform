"""BACKGROUND_LOOPS_ENABLED controls whether the app lifespan starts its loops (test isolation)."""

import asyncio

import pytest
from app.config import get_settings

LOOP_NAMES = (
    "bind_expiry_loop",
    "offline_monitor_loop",
    "pending_dispense_monitor_loop",
    "admin_session_monitor_loop",
)


@pytest.mark.parametrize(("flag", "expected_started"), [("false", 0), ("true", len(LOOP_NAMES))])
def test_lifespan_starts_loops_only_when_enabled(monkeypatch, flag, expected_started) -> None:
    from app import main as app_main
    from fastapi import FastAPI

    monkeypatch.setenv("BACKGROUND_LOOPS_ENABLED", flag)
    get_settings.cache_clear()
    started: list[str] = []

    async def fake_loop(application) -> None:
        started.append("loop")
        await asyncio.sleep(3600)

    for name in LOOP_NAMES:
        monkeypatch.setattr(app_main, name, fake_loop)

    async def run() -> None:
        async with app_main.lifespan(FastAPI()):
            await asyncio.sleep(0)
            assert len(started) == expected_started

    asyncio.run(run())
