"""The knowledge library's runner, run by hand (not a scheduled job).

`check` reads each source that is in use, has an address and is marked to be checked, and
loads what it finds as a pending release (an unchanged file is skipped). `load` loads a file
on disk, for a file too large to upload in the staff portal. Either way the release waits for
staff to approve and publish it in the staff portal.

    uv run --frozen --no-sync python -m connect.hosts.scheduler.knowledge check
    uv run --frozen --no-sync python -m connect.hosts.scheduler.knowledge load cms_ncd ./ncd.zip
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import structlog

from connect.composition.knowledge.wiring import library_service
from connect.platform.common.errors import ConflictError, ServiceUnavailableError, ValidationError
from connect.platform.config.settings import Settings, load_settings
from connect.platform.observability.logging import configure_logging
from connect.platform.persistence.databases import get_databases

log = structlog.get_logger(__name__)

RUNNER = "runner:knowledge"


async def check_sources(settings: Settings) -> int:
    """Load a pending release from every source marked to be checked. Returns how many."""
    loaded = 0
    async with get_databases(settings).platform() as session:
        library = library_service(session, settings)
        for view in await library.sources():
            source = view.source
            if not (source.active and source.auto_check and source.url.strip()):
                continue
            try:
                release = await library.fetch(view.info.code, by=RUNNER)
                await session.commit()
                loaded += 1
                log.info(
                    "knowledge.source_checked", source=view.info.code, items=release.item_count
                )
            except ConflictError, ValidationError, ServiceUnavailableError:
                await session.rollback()
                log.info("knowledge.source_unchanged_or_refused", source=view.info.code)
            except Exception:  # One source must not stop the others.
                await session.rollback()
                log.warning("knowledge.source_check_failed", source=view.info.code, exc_info=True)
    return loaded


async def load_file(settings: Settings, code: str, path: Path, version: str = "") -> str:
    """Load one file on disk as a pending release. Returns the release's id."""
    data = await asyncio.to_thread(path.read_bytes)
    async with get_databases(settings).platform() as session:
        try:
            release = await library_service(session, settings).load_file(
                code, data, path.name, by=RUNNER, version=version
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise
    log.info("knowledge.file_loaded", source=code, items=release.item_count)
    return str(release.id)


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    args = sys.argv[1:]
    if args[:1] == ["check"]:
        asyncio.run(check_sources(settings))
        return
    if args[:1] == ["load"] and len(args) in (3, 4):
        asyncio.run(load_file(settings, args[1], Path(args[2]), args[3] if len(args) == 4 else ""))
        return
    raise SystemExit("usage: knowledge check | knowledge load <source> <file> [version]")


if __name__ == "__main__":
    main()
