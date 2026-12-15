"""`connect-migrate`: the release-time database runner (blueprint 22 §3.1, 17 §5).

Order on every release: `control-plane`, then `platform` (both before the hosts roll out),
then `fleet` after the rollout. `provision` creates tenant databases that are waiting.

    connect-migrate bootstrap-local      # local only: roles and the two shared databases
    connect-migrate bootstrap            # once per server (Azure: deploy/jobs/bootstrap)
    connect-migrate control-plane
    connect-migrate platform
    connect-migrate cluster              # register the tenant cluster and its addresses
    connect-migrate provision [--tenant KEY]
    connect-migrate fleet [--plan] [--canary KEY]
    connect-migrate release-quarantine KEY
    connect-migrate audit-verify [--tenant KEY]
    connect-migrate seal-fields [--tenant KEY]
    connect-migrate sign-in-directory [--tenant KEY]
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from typing import Any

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


_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

# What each platform role may do. The app role never bypasses row-level security (D20).
_OWNER = "NOSUPERUSER CREATEDB NOCREATEROLE"
_APP = "NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS"
_PROVISIONER = "NOSUPERUSER CREATEDB CREATEROLE NOBYPASSRLS"


def _identifier(value: str | None, what: str) -> str:
    if not value or not _IDENTIFIER.match(value):
        raise SystemExit(f"{what} must be a plain lowercase PostgreSQL name, got {value!r}")
    return value


def bootstrap_roles(settings: Settings) -> dict[str, tuple[str, str]]:
    """role name → (password, attributes), from the configured URLs. One role used by two
    URLs must have one password."""
    wanted = (
        (settings.control_plane_migration_url, _OWNER),
        (settings.platform_migration_url, _OWNER),
        (settings.control_plane_database_url, _APP),
        (settings.platform_database_url, _APP),
        (settings.tenant_cluster_direct_url, _PROVISIONER),
    )
    roles: dict[str, tuple[str, str]] = {}
    for url, options in wanted:
        found = make_url(url)
        name = _identifier(found.username, "a role name")
        password = found.password or ""
        if not password:
            raise SystemExit(f"the URL for role {name} has no password")
        if name in roles and roles[name] != (password, options):
            raise SystemExit(f"role {name} is configured twice with different settings")
        roles[name] = (password, options)
    return roles


def bootstrap(settings: Settings, admin_url: str) -> None:
    """Create or update the platform roles and the two shared databases, with the
    passwords in the configured URLs. Safe to run again.

    `admin_url` is the server administrator. On Azure that is `connect_admin`, a member of
    `azure_pg_admin`, not a superuser: from PostgreSQL 16 a database can only be given to an
    owner the creator may act as, so the administrator grants itself the owner role first.
    """
    roles = bootstrap_roles(settings)
    owner = _identifier(make_url(settings.control_plane_migration_url).username, "owner")
    if _identifier(make_url(settings.platform_migration_url).username, "owner") != owner:
        raise SystemExit("the control-plane and platform databases must have one owner role")
    databases = [
        _identifier(make_url(url).database, "a database name")
        for url in (settings.control_plane_migration_url, settings.platform_migration_url)
    ]
    engine = create_engine(admin_url, poolclass=pool.NullPool, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            superuser = bool(
                connection.execute(
                    text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
                ).scalar()
            )
            for name, (password, options) in roles.items():
                existing = connection.execute(
                    text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = :n"),
                    {"n": name},
                ).first()
                quoted = password.replace("'", "''")
                if existing is None:
                    connection.exec_driver_sql(
                        f"CREATE ROLE {name} WITH LOGIN {options} PASSWORD '{quoted}'"
                    )
                    print(f"role {name}: created")
                    continue
                if not superuser:
                    # Only a superuser may even restate SUPERUSER or BYPASSRLS. A role that
                    # has either must be fixed by hand; it is never left that way silently.
                    if existing.rolsuper or existing.rolbypassrls:
                        raise SystemExit(
                            f"role {name} is a superuser or bypasses row-level security; "
                            "remove that by hand first"
                        )
                    options = " ".join(
                        word
                        for word in options.split()
                        if word not in ("NOSUPERUSER", "NOBYPASSRLS")
                    )
                connection.exec_driver_sql(
                    f"ALTER ROLE {name} WITH LOGIN {options} PASSWORD '{quoted}'"
                )
                print(f"role {name}: updated")
            if not superuser:
                member = connection.execute(
                    text("SELECT pg_has_role(current_user, :owner, 'SET')"), {"owner": owner}
                ).scalar()
                if not member:
                    connection.exec_driver_sql(f"GRANT {owner} TO current_user")
            for name in databases:
                exists = connection.execute(
                    text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}
                ).scalar()
                if not exists:
                    connection.exec_driver_sql(
                        f"CREATE DATABASE {name} OWNER {owner} ENCODING 'UTF8'"
                    )
                print(f"database {name}: {'present' if exists else 'created'}")
    finally:
        engine.dispose()


_HYDRA = "NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS"


def bootstrap_hydra(hydra_url: str, admin_url: str) -> None:
    """Create or update Ory Hydra's own role and database, from Hydra's DSN
    (`postgres://hydra:...@host:5432/connect_hydra?sslmode=require`). Hydra owns its database
    and runs its own migrations; it can reach nothing else. Safe to run again."""
    found = make_url(hydra_url)
    role = _identifier(found.username, "Hydra's role name")
    database = _identifier(found.database, "Hydra's database name")
    password = found.password or ""
    if not password:
        raise SystemExit("Hydra's database URL has no password")
    quoted = password.replace("'", "''")
    engine = create_engine(admin_url, poolclass=pool.NullPool, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            superuser = bool(
                connection.execute(
                    text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
                ).scalar()
            )
            options = _HYDRA if superuser else "NOCREATEDB NOCREATEROLE"
            existing = connection.execute(
                text("SELECT 1 FROM pg_roles WHERE rolname = :n"), {"n": role}
            ).scalar()
            verb = "ALTER" if existing else "CREATE"
            connection.exec_driver_sql(
                f"{verb} ROLE {role} WITH LOGIN {options} PASSWORD '{quoted}'"
            )
            print(f"role {role}: {'updated' if existing else 'created'}")
            if not superuser:
                member = connection.execute(
                    text("SELECT pg_has_role(current_user, :r, 'SET')"), {"r": role}
                ).scalar()
                if not member:
                    connection.exec_driver_sql(f"GRANT {role} TO current_user")
            exists = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": database}
            ).scalar()
            if not exists:
                connection.exec_driver_sql(
                    f"CREATE DATABASE {database} OWNER {role} ENCODING 'UTF8'"
                )
            print(f"database {database}: {'present' if exists else 'created'}")
    finally:
        engine.dispose()


def _admin_url() -> str:
    admin = os.environ.get("CONNECT_BOOTSTRAP_SUPERUSER_URL", "")
    if not admin:
        raise SystemExit("set CONNECT_BOOTSTRAP_SUPERUSER_URL to the server administrator")
    return admin


def bootstrap_local(settings: Settings) -> None:
    """Local development: `bootstrap` against the local server's superuser."""
    if settings.env != "local":
        raise SystemExit("bootstrap-local runs only with CONNECT_ENV=local")
    bootstrap(settings, _admin_url())
    print("local roles and databases are ready")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="connect-migrate")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("bootstrap-local")
    commands.add_parser(
        "bootstrap", help="once per server: roles and the shared databases (needs the admin URL)"
    )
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
    audit = commands.add_parser("audit-verify", help="check every tenant's audit hash chain")
    audit.add_argument("--tenant", default="", help="a tenant key; default: every active tenant")
    seal = commands.add_parser("seal-fields", help="seal tax ids and phones still in plaintext")
    seal.add_argument("--tenant", default="", help="a tenant key; default: every active tenant")
    directory = commands.add_parser(
        "sign-in-directory", help="rebuild which organizations each email and passkey belong to"
    )
    directory.add_argument("--tenant", default="", help="a tenant key; default: every active one")
    args = parser.parse_args(argv)

    settings = load_settings()
    configure_logging(settings)
    if args.command == "bootstrap-local":
        bootstrap_local(settings)
    elif args.command == "bootstrap":
        bootstrap(settings, _admin_url())
        # Hydra's database lives on the same server (ADR-003); only when its DSN is mounted.
        hydra_url = os.environ.get("CONNECT_HYDRA_DATABASE_URL", "")
        if hydra_url:
            bootstrap_hydra(hydra_url, _admin_url())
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
    elif args.command == "audit-verify":
        return audit_verify(settings, tenant=args.tenant)
    elif args.command == "seal-fields":
        return seal_fields(settings, tenant=args.tenant)
    elif args.command == "sign-in-directory":
        return rebuild_sign_in_directory(settings, tenant=args.tenant)
    return 0


def rebuild_sign_in_directory(settings: Settings, *, tenant: str = "") -> int:
    """Rewrite the sign-in directory (D41) from each organization's own accounts and passkeys.
    Safe to run any time; run it once after cp_0005 for the accounts that already exist."""
    import asyncio

    from connect.platform.persistence.databases import get_databases
    from connect.platform.persistence.sign_in_directory import rebuild

    rows = _active_tenants(settings, tenant)

    async def rebuild_all() -> int:
        databases = get_databases(settings)
        failed = 0
        for row in rows:
            try:
                async with databases.tenant(row.id, require_serving=False) as session:
                    emails = list(
                        (await session.execute(text("SELECT email FROM app_user"))).scalars()
                    )
                    passkeys = [
                        bytes(item)
                        for item in (
                            await session.execute(text("SELECT credential_id FROM user_passkey"))
                        ).scalars()
                    ]
                    await session.rollback()
                await rebuild(
                    databases.control_plane, row.id, emails=emails, credential_ids=passkeys
                )
                print(f"{row.key}: {len(emails)} accounts, {len(passkeys)} passkeys")
                # One organization at a time: do not hold a pool open for each of them.
                await databases.tenant_engines.dispose_all()
            except Exception as exc:
                failed += 1
                print(f"{row.key}: failed ({type(exc).__name__})")
        await databases.close()
        return 1 if failed else 0

    return asyncio.run(rebuild_all())


def _active_tenants(settings: Settings, tenant: str) -> list[Any]:
    session = fleet_for(settings).staff_session()
    try:
        apply_session_context_sync(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        query = "SELECT id, key FROM tenants WHERE status = 'active' AND database_name IS NOT NULL"
        params: dict[str, str] = {}
        if tenant:
            query += " AND key = :key"
            params = {"key": tenant}
        rows = list(session.execute(text(query + " ORDER BY key"), params).all())
        session.rollback()
    finally:
        session.close()
    return rows


def seal_fields(settings: Settings, *, tenant: str = "") -> int:
    """Seal the tax ids and phone numbers saved before field encryption (D38). Safe to run
    again: rows already sealed are skipped. One transaction per tenant."""
    import asyncio

    from connect.modules.identity.infrastructure.repository import SqlUserRepository
    from connect.modules.tenants.infrastructure.models import ProfileRow
    from connect.modules.tenants.infrastructure.setup_repository import SqlProfileStore
    from connect.platform.persistence.databases import get_databases

    rows = _active_tenants(settings, tenant)

    async def seal_all() -> int:
        databases = get_databases(settings)
        failed = 0
        for row in rows:
            try:
                async with databases.tenant(row.id) as session:
                    profiles = 0
                    profile = await session.get(ProfileRow, row.id)
                    if profile is not None and profile.tax_id:
                        await SqlProfileStore(session).seal_tax_id(profile, profile.tax_id)
                        profiles = 1
                    users = SqlUserRepository(session)
                    waiting = (
                        await session.execute(text("SELECT id FROM app_user WHERE phone <> ''"))
                    ).scalars()
                    phones = sum([await users.seal_phone(user_id) for user_id in waiting])
                    await session.commit()
                print(f"{row.key}: sealed {profiles} tax id, {phones} phone numbers")
            except Exception as exc:
                failed += 1
                print(f"{row.key}: failed ({type(exc).__name__})")
        return 1 if failed else 0

    return asyncio.run(seal_all())


def audit_verify(settings: Settings, *, tenant: str = "") -> int:
    """Recompute every active tenant's audit chain (entries before t_0116; newer ones are
    counted as not sealed yet, until audit step 2). Prints one line per tenant with the head
    (place and hash prefix) to compare with an earlier run; 1 if any chain is broken."""
    import asyncio

    from connect.platform.persistence.audit_log import verify_chain
    from connect.platform.persistence.databases import get_databases

    rows = _active_tenants(settings, tenant)

    async def check_all() -> int:
        databases = get_databases(settings)
        broken = 0
        for row in rows:
            async with databases.tenant(row.id) as tenant_session:
                report = await verify_chain(tenant_session)
                unsealed = (
                    await tenant_session.execute(text("SELECT count(*) FROM audit_entry"))
                ).scalar_one() - report.entries
                await tenant_session.rollback()
            head = report.head_hash.hex()[:16]
            if report.intact:
                print(
                    f"{row.key}: intact, {report.entries} entries before t_0116, head"
                    f" {report.head_seq} {head}; {unsealed} newer entries not sealed yet"
                )
            else:
                broken += 1
                print(f"{row.key}: BROKEN at {report.broken_at} ({report.reason})")
        return 1 if broken else 0

    return asyncio.run(check_all())


if __name__ == "__main__":
    sys.exit(main())
