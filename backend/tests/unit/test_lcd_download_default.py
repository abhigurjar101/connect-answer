"""CMS's Current LCDs file is read by default (switched on by the owner, 1 December 2026),
and tests never reach it."""

from __future__ import annotations

import asyncio

import pytest

from connect.hosts.scheduler.lcd import refresh_medicare_lcds
from connect.platform.config.settings import Settings

CMS_CURRENT_LCDS = (
    "https://downloads.cms.gov/medicare-coverage-database/downloads/exports/current_lcd.zip"
)


def test_the_default_setting_is_cms_current_lcds(monkeypatch: pytest.MonkeyPatch) -> None:
    # The root conftest switches it off for tests; the app's own default is CMS's file.
    monkeypatch.delenv("CONNECT_INTAKE_LCD_DOWNLOAD_URL", raising=False)
    assert Settings(_env_file=None).intake_lcd_download_url == CMS_CURRENT_LCDS  # type: ignore[call-arg]


@pytest.mark.parametrize("value", ["off", "OFF", "none", " off "])
def test_switched_off_fetches_nothing(value: str) -> None:
    settings = Settings(_env_file=None, intake_lcd_download_url=value)  # type: ignore[call-arg]
    outcome = asyncio.run(refresh_medicare_lcds(settings))
    assert outcome.tried == 0


def test_tests_never_reach_cms() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.intake_lcd_download_url.lower() == "off"
