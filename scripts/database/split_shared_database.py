"""One-time move from the former shared database (row-level security) to database per tenant.

    uv run python scripts/database/split_shared_database.py --source <owner URL of the old database>

Reads every table of the old database as its owner (row-level security is lifted inside a
transaction that is rolled back, so the old database is not changed), then:
  1. copies the control-plane and platform tables into the new shared databases, giving each
     tenant a registry key;
  2. provisions one database per tenant with `connect-migrate`'s fleet code;
  3. copies each tenant's rows into its own database.
Run it once, on an empty new layout. It refuses to run twice.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterable

from sqlalchemy import Connection, MetaData, Table, create_engine, pool, text
from sqlalchemy.orm import sessionmaker

from connect.hosts.migrate.main import cluster_for, fleet_for
from connect.modules.tenants.infrastructure.fleet import database_reference
from connect.platform.config.settings import load_settings
from connect.platform.persistence.databases import build_secret_store
from connect.platform.tenancy.registry import TenantRegistry

CONTROL = [
    "users",
    "user_credentials",
    "user_tokens",
    "user_sessions",
    "auth_events",
    "tenants",
    "tenant_memberships",
    "tenant_invitations",
    "organization_invitations",
    "staff_audit_log",
    "billing_plans",
    "tenant_subscriptions",
    "tenant_payment_methods",
    "billing_invoices",
    "tenant_modules",
    "staff_alerts",
]
PLATFORM = ["concierge_leads", "concierge_voice_calls"]
TENANT_FIXED = ["tenant_profiles", "tenant_branches", "tenant_onboarding_skips"]


def tenant_key(slug: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]", "", slug.lower()) or "tenant"
    if not base[0].isalpha():
        base = "t" + base
    base = base[:36].ljust(3, "x")
    key, number = base, 1
    while key in taken:
        number += 1
        key = f"{base[:36]}{number}"
    taken.add(key)
    return key


def ordered(connection: Connection, tables: Iterable[str]) -> list[str]:
    """Parents before children, by foreign keys."""
    wanted = list(tables)
    edges = connection.execute(
        text(
            "SELECT c.conrelid::regclass::text AS child, c.confrelid::regclass::text AS parent"
            " FROM pg_constraint c WHERE c.contype = 'f'"
        )
    ).all()
    parents = {
        name: {
            e.parent.removeprefix("public.")
            for e in edges
            if e.child.removeprefix("public.") == name
        }
        for name in wanted
    }
    result: list[str] = []
    while len(result) < len(wanted):
        progressed = False
        for name in wanted:
            if name in result:
                continue
            if all(
                parent in result or parent not in wanted or parent == name
                for parent in parents[name]
            ):
                result.append(name)
                progressed = True
        if not progressed:
            raise SystemExit("foreign keys form a cycle")
    return result


def read_all(
    source: Connection, table: str, where: str = "", params: dict[str, object] | None = None
) -> list[dict[str, object]]:
    rows = (
        source.execute(text(f"SELECT * FROM public.{table} {where}"), params or {}).mappings().all()
    )
    return [dict(row) for row in rows]


def write(target: Connection, table: str, rows: list[dict[str, object]]) -> None:
    if not rows:
        return
    reflected = Table(table, MetaData(), autoload_with=target)
    known = set(reflected.columns.keys())
    target.execute(
        reflected.insert(), [{k: v for k, v in row.items() if k in known} for row in rows]
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="owner URL of the old shared database")
    parser.add_argument(
        "--tenants-only",
        action="store_true",
        help="skip the shared databases; provision and fill tenant databases that are still empty",
    )
    args = parser.parse_args()
    settings = load_settings()
    source_engine = create_engine(args.source, poolclass=pool.NullPool)
    control_engine = create_engine(settings.control_plane_migration_url, poolclass=pool.NullPool)
    platform_engine = create_engine(settings.platform_migration_url, poolclass=pool.NullPool)

    with source_engine.connect() as source:
        names = (
            source.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
            .scalars()
            .all()
        )
        for name in names:
            source.exec_driver_sql(f"ALTER TABLE public.{name} NO FORCE ROW LEVEL SECURITY")
        tenant_tables = TENANT_FIXED + sorted(n for n in names if n.startswith("sales_"))

        with control_engine.connect() as control:
            if args.tenants_only:
                pass
            elif control.execute(text("SELECT count(*) FROM tenants")).scalar():
                raise SystemExit("the control plane already has tenants; this runs once")
            for name in [] if args.tenants_only else CONTROL:
                control.exec_driver_sql(f"ALTER TABLE public.{name} NO FORCE ROW LEVEL SECURITY")
            taken: set[str] = set()
            for name in [] if args.tenants_only else ordered(control, CONTROL):
                rows = read_all(source, name)
                if name == "tenants":
                    for row in rows:
                        row["key"] = tenant_key(str(row["slug"]), taken)
                        row["status"] = "provisioning"
                write(control, name, rows)
                print(f"control plane  {name}: {len(rows)}")
            for name in CONTROL:
                control.exec_driver_sql(f"ALTER TABLE public.{name} FORCE ROW LEVEL SECURITY")
            control.commit()

        with platform_engine.begin() as platform_db:
            for name in [] if args.tenants_only else PLATFORM:
                rows = read_all(source, name)
                write(platform_db, name, rows)
                print(f"platform       {name}: {len(rows)}")

        fleet = fleet_for(settings)
        cluster = cluster_for(settings, fleet)
        with control_engine.connect() as control:
            # The registry keeps row-level security until the identity move (decision D20).
            control.execute(text("SELECT set_config('app.principal_kind', 'staff', false)"))
            tenants = control.execute(text("SELECT id, key FROM tenants ORDER BY key")).all()
            if not tenants:
                raise SystemExit("the control plane has no tenants")
        secrets = build_secret_store(settings)
        registry = TenantRegistry(sessionmaker(bind=control_engine), secrets)
        for tenant in tenants:
            fleet.provision(tenant.id, cluster=cluster)
            record = registry.by_id(tenant.id)
            target_url = registry.database(record, role="migrate", direct=True).url
            target_engine = create_engine(target_url, poolclass=pool.NullPool)
            with target_engine.begin() as target:
                filled = (
                    target.execute(text("SELECT count(*) FROM sales_agents")).scalar()
                    or target.execute(text("SELECT count(*) FROM tenant_profiles")).scalar()
                )
                if filled:
                    print(f"tenant {tenant.key}: already filled")
                    continue
                copied = 0
                for name in ordered(target, tenant_tables):
                    rows = read_all(source, name, "WHERE tenant_id = :t", {"t": tenant.id})
                    write(target, name, rows)
                    copied += len(rows)
            target_engine.dispose()
            print(
                f"tenant {tenant.key}: database {database_reference(tenant.key)} with {copied} rows"
            )
        source.rollback()
    for engine in (source_engine, control_engine, platform_engine):
        engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
