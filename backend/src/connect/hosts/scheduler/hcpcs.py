"""The weekly check of CMS's HCPCS Level II file: `refresh-hcpcs-codes`.

The file named by `reference_hcpcs_download_url` (CMS's quarterly "alpha-numeric HCPCS
file" zip, such as `.../files/zip/october-2026-alpha-numeric-hcpcs-file.zip`, or a copy
of it on disk) is read once per pass, then kept as reference data in each active
organization's database: the codes in force on the file's effective date, with their
short and long descriptions and pricing indicators. An organization that already has
this file (the same effective date and source) is not written again, so a weekly check
writes only when the setting names a new quarter's file.

With the setting empty nothing is fetched and the pass does nothing.

Run once by hand, with the URL or a downloaded copy:

    uv run --frozen --no-sync python -m connect.hosts.scheduler.hcpcs https://www.cms.gov/files/zip/october-2026-alpha-numeric-hcpcs-file.zip
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable
from datetime import date
from uuid import UUID

import structlog
from sqlalchemy import text

from connect.composition.knowledge.wiring import hcpcs_items, record_job_release
from connect.composition.reference.wiring import hcpcs_reference
from connect.hosts.scheduler.lcd import read_download
from connect.modules.reference.domain.hcpcs import HcpcsCode
from connect.modules.reference.infrastructure.hcpcs_download import (
    file_in_force,
    first_codes,
    hcpcs_of,
)
from connect.platform.config.settings import Settings, load_settings
from connect.platform.jobs import TenantPass, each_tenant
from connect.platform.observability.logging import configure_logging
from connect.platform.persistence.databases import Databases, get_databases
from connect.platform.tenancy.context import apply_session_context, require_rls

log = structlog.get_logger()


async def load_hcpcs_download(location: str) -> tuple[date, list[HcpcsCode]]:
    data = await asyncio.to_thread(read_download, location)
    effective, found = await asyncio.to_thread(hcpcs_of, data, location[-300:])
    log.info(
        "reference.hcpcs_read",
        codes=len(found),
        effective=effective.isoformat(),
        first=first_codes(found),
    )
    return effective, found


async def _active_tenants(databases: Databases) -> list[UUID]:
    """Every active organization. The codes are shared reference data for Intake and
    billing. When the list cannot be read the error goes to the scheduler."""
    session = databases.control_plane()
    try:
        await require_rls(session)
        await apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        found = await session.execute(text("SELECT id FROM tenants WHERE status = 'active'"))
        return list(found.scalars().all())
    finally:
        await session.rollback()
        await session.close()


def resolve_location(where: str, today: date, fetch: Callable[[str], bytes] = read_download) -> str:
    """The file to read. A ZIP address or a path is used as it is. Any other web address is
    read as CMS's quarterly update page, and the newest quarter's file already in effect is
    picked from it, so the setting never needs changing each quarter."""
    if not where.startswith(("https://", "http://")) or where.lower().endswith(".zip"):
        return where
    page = fetch(where).decode("utf-8", errors="replace")
    found = file_in_force(page, today)
    if found is None:
        raise ValueError("CMS's HCPCS page lists no file in effect yet")
    log.info("reference.hcpcs_file_chosen", file=found.rsplit("/", 1)[-1])
    return found


async def refresh_hcpcs_codes(settings: Settings, location: str = "") -> TenantPass:
    """Read the file once, then keep its codes for each active organization."""
    where = location or settings.reference_hcpcs_download_url.strip()
    if where.lower() in ("", "off", "none"):
        return TenantPass()
    databases = get_databases(settings)
    # The organizations first: with none to load into, nothing is downloaded.
    tenants = await _active_tenants(databases)
    if not tenants:
        return TenantPass()
    where = await asyncio.to_thread(resolve_location, where, date.today())
    effective, found = await load_hcpcs_download(where)
    source = where[-500:]
    # The shared knowledge library records this file as a release (never stops the job).
    await record_job_release(
        settings,
        "cms_hcpcs",
        lambda: hcpcs_items(found),
        job="refresh-hcpcs-codes",
        version=effective.isoformat(),
        effective_from=effective,
        file_name=where.rsplit("/", 1)[-1],
    )

    async def one(tenant_id: UUID) -> int:
        async with databases.tenant(tenant_id, role="worker") as session:
            try:
                done = await hcpcs_reference(session).load(
                    tenant_id, found, effective=effective, source=source
                )
                await session.commit()
            except Exception:
                await session.rollback()
                raise
        return done.kept

    return await each_tenant(tenants, one, event="reference.hcpcs_refresh_failed")


def main() -> None:
    """Run one load now: the file or URL given, else the setting."""
    settings = load_settings()
    configure_logging(settings)
    where = sys.argv[1] if len(sys.argv) > 1 else ""
    outcome = asyncio.run(refresh_hcpcs_codes(settings, where))
    log.info(
        "reference.hcpcs_refresh_done",
        organizations=outcome.tried,
        failed=outcome.failed,
        kept=outcome.handled,
    )


if __name__ == "__main__":
    main()
