"""`connect-load`: the staff tool that loads a client's records from a load folder.

    connect-load validate  --tenant <key or id> --folder <path> [--by <name>]
    connect-load validate  --tenant <key or id> --legacy-tables <path> [--by <name>]
    connect-load load      --tenant <key or id> --folder <path> [--by <name>]
    connect-load reconcile --tenant <key or id> --folder <path> [--by <name>]
    connect-load runs      --tenant <key or id>
    connect-load problems  --tenant <key or id> --run <run id>

It sits beside `connect-migrate` and, like it, is run by staff on a machine inside the data
boundary, never on a host's start. It moves records, not schemas: the organization's
database must already be migrated. An organization that is not active in the registry with
its own database is refused. Validating writes nothing to the organization's records.
It prints counts and problems, never a record's values. Ctrl+C cancels a run.

`--legacy-tables` reads a folder of the existing product's table exports (`order_type_ref.csv`,
`ai_config.csv` and the others named in `loader/domain/legacy_tables.py`) in place of a load
folder: they become order type and AI config drafts, never overwriting, without the rows
being written out or shown. Notes on what was left out are printed as counts.

"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import text

from connect.composition.documents.wiring import object_store
from connect.composition.loader.wiring import loader_with
from connect.hosts.migrate.main import fleet_for
from connect.modules.loader.application.ports import FolderError
from connect.modules.loader.domain.runs import Run, RunMode
from connect.modules.loader.infrastructure.folder import DiskFolder
from connect.modules.loader.infrastructure.legacy_tables import LegacyTablesFolder
from connect.platform.common.errors import NotFoundError
from connect.platform.config.settings import Settings, load_settings
from connect.platform.observability.logging import configure_logging
from connect.platform.persistence.databases import get_databases
from connect.platform.tenancy.context import apply_session_context_sync


def find_tenant(settings: Settings, value: str) -> UUID | None:
    """An active organization with its own database, by its key or its id."""
    session = fleet_for(settings).staff_session()
    try:
        apply_session_context_sync(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        found = session.execute(
            text(
                "SELECT id FROM tenants WHERE status = 'active' AND database_name IS NOT NULL"
                " AND (key = :value OR id::text = :value)"
            ),
            {"value": value.strip()},
        ).scalar()
        session.rollback()
    finally:
        session.close()
    return found if isinstance(found, UUID) else None


def report(run: Run) -> str:
    lines = [
        f"run {run.id}: {run.mode} {run.status}" + (f" ({run.message})" if run.message else ""),
        f"problems: {run.problem_count}",
    ]
    for kind, counts in run.counts.items():
        shown = ", ".join(f"{name} {value}" for name, value in counts.items() if value)
        lines.append(f"  {kind}: {shown or 'nothing'}")
    return "\n".join(lines)


async def _run(
    settings: Settings,
    tenant_id: UUID,
    folder: DiskFolder | LegacyTablesFolder,
    mode: RunMode,
    by: str,
) -> Run:
    databases = get_databases(settings)
    files = object_store(settings)
    async with databases.tenant(tenant_id) as session:
        loader = loader_with(session, tenant_id, files)
        run = await loader.start(tenant_id, folder, mode, run_by=by)
        try:
            return await loader.go(run, folder)
        except KeyboardInterrupt, asyncio.CancelledError:
            await session.rollback()
            return await loader.cancel(tenant_id, run.id)


async def _read(settings: Settings, tenant_id: UUID, run_id: UUID | None) -> list[str]:
    async with get_databases(settings).tenant(tenant_id) as session:
        loader = loader_with(session, tenant_id, object_store(settings))
        if run_id is None:
            return [report(r) for r in await loader.runs(tenant_id)] or ["no runs yet"]
        return [
            f"{p.kind or '-'} row {p.row} {p.field or '-'}: {p.reason}"
            for p in await loader.problems(tenant_id, run_id, limit=5000)
        ]


def main(argv: list[str] | None = None, *, settings: Settings | None = None) -> int:
    parser = argparse.ArgumentParser(prog="connect-load")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("validate", "load", "reconcile"):
        command = commands.add_parser(name)
        command.add_argument("--tenant", required=True, help="the organization's key or id")
        source = command.add_mutually_exclusive_group(required=True)
        source.add_argument("--folder", help="the load folder")
        source.add_argument(
            "--legacy-tables", help="a folder of the existing product's table exports"
        )
        command.add_argument("--by", default="", help="who runs it, for the run's record")
    runs = commands.add_parser("runs")
    runs.add_argument("--tenant", required=True)
    problems = commands.add_parser("problems")
    problems.add_argument("--tenant", required=True)
    problems.add_argument("--run", required=True)
    args: Any = parser.parse_args(argv)

    resolved = settings or load_settings()
    configure_logging(resolved)
    tenant_id = find_tenant(resolved, args.tenant)
    if tenant_id is None:
        print("no active organization with its own database has that key or id", file=sys.stderr)
        return 2
    if args.command in ("runs", "problems"):
        try:
            run_id = UUID(args.run) if args.command == "problems" else None
        except ValueError:
            print("a run is named by its id", file=sys.stderr)
            return 2
        try:
            lines = asyncio.run(_read(resolved, tenant_id, run_id))
        except NotFoundError as error:
            print(str(error), file=sys.stderr)
            return 2
        for line in lines or ["no problems"]:
            print(line)
        return 0
    try:
        folder: DiskFolder | LegacyTablesFolder
        if args.legacy_tables:
            folder = LegacyTablesFolder(Path(args.legacy_tables))
            for note in folder.notes:
                print(f"note: {note}")
        else:
            folder = DiskFolder(Path(args.folder))
    except FolderError as error:
        print(str(error), file=sys.stderr)
        return 2
    run = asyncio.run(_run(resolved, tenant_id, folder, args.command, args.by))
    print(report(run))
    return 0 if run.status in ("validated", "done") else 1


if __name__ == "__main__":
    sys.exit(main())
