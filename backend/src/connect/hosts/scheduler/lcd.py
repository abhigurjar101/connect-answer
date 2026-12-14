"""The weekly load of Medicare's LCDs into Intake's reference: `refresh-medicare-lcds`.

The download named by `intake_lcd_download_url` (CMS's Medicare Coverage Database "Current
LCDs" zip, or a copy of it on disk) is read once per pass, then kept for each organization
paying for the Intake employee: the LCDs for equipment and supplies, and any a base rule set
cites. When a newer version than an approved base rule set cites is found, that rule set
shows "Medicare changed: review" on Intake's Rules screen until a person approves a new
version citing it. No rule set is changed here.

The default is CMS's own address for the current file. With the setting "off" nothing is
fetched and the pass does nothing.

Run once by hand, with the setting or a file downloaded from cms.gov:

    uv run --frozen --no-sync python -m connect.hosts.scheduler.lcd
    uv run --frozen --no-sync python -m connect.hosts.scheduler.lcd C:\\path\\current_lcd.zip
"""

from __future__ import annotations

import asyncio
import sys
from datetime import date
from pathlib import Path
from uuid import UUID

import httpx
import structlog

from connect.composition.intake.wiring import intake_store
from connect.composition.knowledge.wiring import jobs_may_fetch, lcd_items, record_job_release
from connect.composition.rules.wiring import rule_service
from connect.hosts.scheduler.intake import _intake_tenants  # pyright: ignore[reportPrivateUsage]
from connect.modules.intake.application.qualification_rules import QualificationRules
from connect.modules.intake.domain.lcd import Lcd
from connect.modules.intake.infrastructure.lcd_download import first_names, lcds_of
from connect.platform.config.settings import Settings, load_settings
from connect.platform.jobs import TenantPass, each_tenant
from connect.platform.observability.logging import configure_logging
from connect.platform.persistence.databases import get_databases

log = structlog.get_logger()

MAX_DOWNLOAD = 800 * 1024 * 1024


def read_download(location: str) -> bytes:
    """The download's bytes, from an https URL or a file on disk."""
    if location.startswith(("https://", "http://")):
        with httpx.Client(timeout=300.0, follow_redirects=True) as client:
            response = client.get(location)
            response.raise_for_status()
            if len(response.content) > MAX_DOWNLOAD:
                raise ValueError("the LCD download is larger than expected")
            return response.content
    path = Path(location)
    if path.stat().st_size > MAX_DOWNLOAD:
        raise ValueError("the LCD download is larger than expected")
    return path.read_bytes()


async def load_download(location: str) -> list[Lcd]:
    data = await asyncio.to_thread(read_download, location)
    found = await asyncio.to_thread(lcds_of, data, location.rsplit("/", 1)[-1][-200:])
    log.info("intake.lcds_read", lcds=len(found), first=first_names(found))
    return found


async def refresh_medicare_lcds(settings: Settings, location: str = "") -> TenantPass:
    """Load the LCDs once, then keep them for each Intake organization."""
    where = location or settings.intake_lcd_download_url.strip()
    if where.lower() in ("", "off", "none"):
        return TenantPass()
    databases = get_databases(settings)
    # The organizations first: with none using Intake, nothing is downloaded.
    tenants = await _intake_tenants(databases)
    if not tenants:
        return TenantPass()
    if not await jobs_may_fetch(settings, "cms_lcd"):
        # The switch to wait for recorded terms acceptance is on and nobody accepted them.
        return TenantPass()
    found = await load_download(where)
    # The shared knowledge library records this file as a release (never stops the job).
    await record_job_release(
        settings,
        "cms_lcd",
        lambda: lcd_items(found),
        job="refresh-medicare-lcds",
        version=date.today().isoformat(),
        effective_from=None,
        file_name=where.rsplit("/", 1)[-1],
    )

    async def one(tenant_id: UUID) -> int:
        async with databases.tenant(tenant_id, role="worker") as session:
            try:
                desk = QualificationRules(intake_store(session), rule_service(session))
                done = await desk.refresh(tenant_id, found)
                await session.commit()
            except Exception:
                await session.rollback()
                raise
        if done.flagged:
            log.info(
                "intake.lcd_rules_to_review",
                tenant_id=str(tenant_id),
                rule_sets=len(done.flagged),
            )
        return done.kept

    return await each_tenant(tenants, one, event="intake.lcd_refresh_failed")


def main() -> None:
    """Run one load now: the file or URL given, else the setting."""
    settings = load_settings()
    configure_logging(settings)
    where = sys.argv[1] if len(sys.argv) > 1 else ""
    outcome = asyncio.run(refresh_medicare_lcds(settings, where))
    log.info(
        "intake.lcd_refresh_done",
        organizations=outcome.tried,
        failed=outcome.failed,
        kept=outcome.handled,
    )


if __name__ == "__main__":
    main()
