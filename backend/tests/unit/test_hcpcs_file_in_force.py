"""Picking CMS's HCPCS file in effect from the quarterly update page, so the setting never
needs changing each quarter. No real call: the page is a made-up fragment."""

from __future__ import annotations

import asyncio
from datetime import date

import pytest

from connect.hosts.scheduler.hcpcs import refresh_hcpcs_codes, resolve_location
from connect.integrations.npi.nppes import build_nppes
from connect.integrations.npi.order_referring import build_order_referring
from connect.modules.reference.infrastructure.hcpcs_download import (
    QUARTERLY_PAGE,
    file_in_force,
)
from connect.platform.config.settings import Settings

PAGE = """
<a href="/files/zip/january-2026-alpha-numeric-hcpcs-file.zip">January 2026</a>
<a href="/files/zip/october-2026-alpha-numeric-hcpcs-file.zip">October 2026</a>
<a href="/files/zip/january-2027-alpha-numeric-hcpcs-file.zip">January 2027</a>
<a href="/files/zip/july-2026-alpha-numeric-hcpcs-file.zip">July 2026</a>
<a href="/files/zip/april-2024-alpha-numeric-hcpcs-files.zip">April 2024</a>
"""
OCTOBER = "https://www.cms.gov/files/zip/october-2026-alpha-numeric-hcpcs-file.zip"


def test_the_newest_quarter_already_in_effect_is_picked() -> None:
    # 1 December 2026: January 2027 is listed but not in effect yet.
    assert file_in_force(PAGE, date(2026, 12, 1)) == OCTOBER
    # From 1 January 2027 the new quarter is used.
    assert file_in_force(PAGE, date(2027, 1, 1)) == (
        "https://www.cms.gov/files/zip/january-2027-alpha-numeric-hcpcs-file.zip"
    )
    # Older spelling "hcpcs-files" is read too.
    assert file_in_force(PAGE, date(2024, 5, 1)) == (
        "https://www.cms.gov/files/zip/april-2024-alpha-numeric-hcpcs-files.zip"
    )
    assert file_in_force("<p>nothing here</p>", date(2026, 12, 1)) is None


def test_the_setting_resolves_to_a_file() -> None:
    fetched: list[str] = []

    def fetch(url: str) -> bytes:
        fetched.append(url)
        return PAGE.encode()

    today = date(2026, 12, 1)
    assert resolve_location(QUARTERLY_PAGE, today, fetch) == OCTOBER
    assert fetched == [QUARTERLY_PAGE]
    # A zip's own address or a file on disk is used as it is, with nothing fetched.
    assert resolve_location(OCTOBER, today, fetch) == OCTOBER
    assert resolve_location("C:/downloads/hcpcs.zip", today, fetch) == "C:/downloads/hcpcs.zip"
    assert len(fetched) == 1
    with pytest.raises(ValueError):
        resolve_location(QUARTERLY_PAGE, today, lambda url: b"<p>no files</p>")


def test_the_default_setting_is_cms_quarterly_page(monkeypatch: pytest.MonkeyPatch) -> None:
    # The root conftest switches it off for tests; the app's own default is CMS's page.
    monkeypatch.delenv("CONNECT_REFERENCE_HCPCS_DOWNLOAD_URL", raising=False)
    assert Settings(_env_file=None).reference_hcpcs_download_url == QUARTERLY_PAGE  # type: ignore[call-arg]


def test_tests_never_reach_the_public_sources() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert build_nppes(settings.intake_nppes_url) is None
    assert build_order_referring(settings.intake_pecos_order_referring_source) is None
    assert settings.reference_hcpcs_download_url.lower() == "off"
    outcome = asyncio.run(refresh_hcpcs_codes(settings))
    assert outcome.tried == 0  # switched off: nothing fetched, nothing loaded
