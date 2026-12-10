"""The weekly check of CMS's ICD-10-CM code file: `refresh-icd10-codes`.

Mirrors `refresh-hcpcs-codes`. The file named by `reference_icd10_download_url` (CMS's
"code descriptions in tabular order" zip holding `icd10cm_order_<year>.txt`, or a copy of
it on disk) is read once per pass, then kept as reference data in each active
organization's database, as the hand load on the Orders settings tab does. CMS publishes a
new file each October (in force from 1 October) and sometimes an April update, so the
check is weekly. An organization that already has this file (the same source) is not
written again, so a weekly check writes only when the setting names a new file. Codes an
organization added by hand are kept.

With the setting empty or "off" (the default) nothing is fetched and the pass does nothing.

Run once by hand, with the URL or a downloaded copy:

    uv run --frozen --no-sync python -m connect.hosts.scheduler.icd https://www.cms.gov/files/zip/2027-code-descriptions-tabular-order.zip
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable
from uuid import UUID

import structlog

from connect.hosts.scheduler.hcpcs import _active_tenants  # pyright: ignore[reportPrivateUsage]
from connect.hosts.scheduler.lcd import read_download
from connect.modules.reference.application.icd import IcdLookup
from connect.modules.reference.domain.icd import IcdCode
from connect.modules.reference.infrastructure.icd_file import read_order_file
from connect.modules.reference.infrastructure.icd_repository import SqlIcdStore
from connect.platform.config.settings import Settings, load_settings
from connect.platform.jobs import TenantPass, each_tenant
from connect.platform.observability.logging import configure_logging
from connect.platform.persistence.databases import get_databases

log = structlog.get_logger()

SWITCHED_OFF = ("", "off", "none")


async def load_icd_download(
    location: str, fetch: Callable[[str], bytes] = read_download
) -> list[IcdCode]:
    data = await asyncio.to_thread(fetch, location)
    found = await asyncio.to_thread(read_order_file, data)
    log.info("reference.icd_read", codes=len(found), first=[c.code for c in found[:3]])
    return found


async def refresh_icd10_codes(
    settings: Settings, location: str = "", fetch: Callable[[str], bytes] = read_download
) -> TenantPass:
    """Read the file once, then keep its codes for each active organization."""
    where = (location or settings.reference_icd10_download_url).strip()
    if where.lower() in SWITCHED_OFF:
        return TenantPass()
    databases = get_databases(settings)
    # The organizations first: with none to load into, nothing is downloaded.
    tenants = await _active_tenants(databases)
    if not tenants:
        return TenantPass()
    found = await load_icd_download(where, fetch)
    source = where[-200:]

    async def one(tenant_id: UUID) -> int:
        async with databases.tenant(tenant_id, role="worker") as session:
            try:
                done = await IcdLookup(SqlIcdStore(session)).refresh(
                    tenant_id, found, source=source
                )
                await session.commit()
            except Exception:
                await session.rollback()
                raise
        return done.kept

    return await each_tenant(tenants, one, event="reference.icd_refresh_failed")


def main() -> None:
    """Run one load now: the file or URL given, else the setting."""
    settings = load_settings()
    configure_logging(settings)
    where = sys.argv[1] if len(sys.argv) > 1 else ""
    outcome = asyncio.run(refresh_icd10_codes(settings, where))
    log.info(
        "reference.icd_refresh_done",
        organizations=outcome.tried,
        failed=outcome.failed,
        kept=outcome.handled,
    )


if __name__ == "__main__":
    main()
