"""`connect-migrate`: the release-time database runner (blueprint 22 §3.1, 17 §5).

Order on every release: `control-plane`, then `platform` (both before the hosts roll out),
then `fleet` after the rollout. `provision` creates tenant databases that are waiting.

    connect-migrate bootstrap-local      # local only: roles and the two shared databases
    connect-migrate control-plane
    connect-migrate platform
    connect-migrate cluster              # register the tenant cluster and its addresses
    connect-migrate provision [--tenant KEY]
    connect-migrate fleet [--plan] [--canary KEY]
    connect-migrate release-quarantine KEY
"""

from __future__ import annotations

import argparse
import os
import sys

from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from connect.modules.tenants.infrastructure.fleet import Cluster, Fleet
from connect.platform.config.settings import Settings, load_settings
from connect.platform.observability.logging import configure_logging
from connect.platform.persistence import migrations
from connect.platform.persistence.databases import build_secret_store
from connect.platform.tenancy.context import apply_session_context_sync


def _base(url: str) -> str:
    """The server address without credentials or database."""
    found = make_url(url)
    return found.set(username=None, password=None, database=None).render_as_string(
        hide_password=False
    )


def fleet_for(settings: Settings) -> Fleet:
    engine = create_engine(settings.control_plane_database_url, poolclass=pool.NullPool)
    return Fleet(
        control_plane=sessionmaker(bind=engine, expire_on_commit=False),
        admin_url=settings.tenant_cluster_direct_url,
        secrets=build_secret_store(settings),
    )


def cluster_for(settings: Settings, fleet: Fleet) -> Cluster:
    return fleet.ensure_cluster(
        code=settings.tenant_cluster_code,
        region=settings.tenant_cluster_region,
        direct_base=_base(settings.tenant_cluster_direct_url),
        pooled_base=_base(settings.tenant_cluster_pooled_url),
    )


def bootstrap_local(settings: Settings) -> None:
    """Local development only: create the shared databases and the three platform roles,
    with the passwords in the configured URLs. Needs a superuser URL in
    `CONNECT_BOOTSTRAP_SUPERUSER_URL`."""
    if settings.env != "local":
        raise SystemExit("bootstrap-local runs only with CONNECT_ENV=local")
    superuser = os.environ.get("CONNECT_BOOTSTRAP_SUPERUSER_URL", "")
    if not superuser:
        raise SystemExit("set CONNECT_BOOTSTRAP_SUPERUSER_URL")
    roles = {
        make_url(settings.control_plane_migration_url): "NOSUPERUSER CREATEDB NOCREATEROLE",
        make_url(
            settings.control_plane_database_url
        ): "NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS",
        make_url(settings.tenant_cluster_direct_url): "NOSUPERUSER CREATEDB CREATEROLE NOBYPASSRLS",
    }
    engine = create_engine(superuser, poolclass=pool.NullPool, isolation_level="AUTOCOMMIT")
    with engine.connect() as connection:
        for url, options in roles.items():
            name, password = url.username, url.password
            exists = (
                connection.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :n"), {"n": name})
            ).scalar()
            verb = "ALTER" if exists else "CREATE"
            connection.exec_driver_sql(
                f"{verb} ROLE {name} WITH LOGIN {options} PASSWORD '{password}'"
            )
        owner = make_url(settings.control_plane_migration_url).username
        for url in (settings.control_plane_migration_url, settings.platform_migration_url):
            name = make_url(url).database
            exists = (
                connection.execute(
                    text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}
                )
            ).scalar()
            if not exists:
                connection.exec_driver_sql(f"CREATE DATABASE {name} OWNER {owner} ENCODING 'UTF8'")
    engine.dispose()
    print("local roles and databases are ready")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="connect-migrate")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("bootstrap-local")
    commands.add_parser("control-plane")
    commands.add_parser("platform")
    commands.add_parser("cluster")
    provision = commands.add_parser("provision")
    provision.add_argument(
        "--tenant", default="", help="a tenant key; default: every tenant waiting"
    )
    fleet = commands.add_parser("fleet")
    fleet.add_argument("--plan", action="store_true")
    fleet.add_argument("--canary", default="")
    release = commands.add_parser("release-quarantine")
    release.add_argument("key")
    commands.add_parser("identity-move", help="copy people into tenant databases (D30, D34)")
    args = parser.parse_args(argv)

    settings = load_settings()
    configure_logging(settings)
    if args.command == "bootstrap-local":
        bootstrap_local(settings)
    elif args.command == "control-plane":
        migrations.upgrade("control_plane", settings.control_plane_migration_url)
    elif args.command == "platform":
        migrations.upgrade("platform", settings.platform_migration_url)
    elif args.command == "identity-move":
        from connect.hosts.migrate.identity_move import move_identity

        print(move_identity(fleet_for(settings)))
    elif args.command == "cluster":
        cluster = cluster_for(settings, fleet_for(settings))
        print(f"cluster {cluster.code} is registered")
    elif args.command == "provision":
        runner = fleet_for(settings)
        cluster = cluster_for(settings, runner)
        session = runner.staff_session()
        try:
            apply_session_context_sync(
                session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
            )
            query = (
                "SELECT id, key FROM tenants WHERE status IN ('provisioning', 'provision_failed')"
            )
            params: dict[str, str] = {}
            if args.tenant:
                query = "SELECT id, key FROM tenants WHERE key = :key"
                params = {"key": args.tenant}
            waiting = (session.execute(text(query), params)).all()
            session.rollback()
        finally:
            session.close()
        failed = 0
        for row in waiting:
            try:
                runner.provision(row.id, cluster=cluster)
                print(f"{row.key}: active")
            except Exception as exc:
                failed += 1
                print(f"{row.key}: failed ({type(exc).__name__})")
        return 1 if failed else 0
    elif args.command == "fleet":
        outcomes = fleet_for(settings).migrate_fleet(canary=args.canary, plan=args.plan)
        for key, outcome in outcomes.items():
            print(f"{key}: {outcome}")
        return 1 if any(item in ("failed", "quarantined") for item in outcomes.values()) else 0
    elif args.command == "release-quarantine":
        fleet_for(settings).release_quarantine(args.key)
    return 0


if __name__ == "__main__":
    sys.exit(main())
