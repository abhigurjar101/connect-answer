"""`connect-migrate bootstrap` against an administrator that is not a superuser, as on Azure
(`connect_admin`, a member of azure_pg_admin with CREATEROLE and CREATEDB)."""

from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, pool, text

from connect.hosts.migrate.main import bootstrap, bootstrap_hydra
from connect.platform.config.settings import Settings
from testsupport import DatabaseUrls, with_database

pytestmark = [pytest.mark.integration]


@pytest.fixture
def names(database_urls: DatabaseUrls) -> Iterator[dict[str, str]]:
    prefix = f"{database_urls.prefix}_bo"
    found = {
        "admin": f"{prefix}_admin",
        "owner": f"{prefix}_owner",
        "app": f"{prefix}_app",
        "provisioner": f"{prefix}_prov",
        "control": f"{prefix}_control",
        "platform": f"{prefix}_platform",
    }
    engine = create_engine(
        with_database(database_urls.server, "postgres"),
        poolclass=pool.NullPool,
        isolation_level="AUTOCOMMIT",
    )

    def clean() -> None:
        with engine.connect() as connection:
            for database in (found["control"], found["platform"]):
                connection.exec_driver_sql(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
            for role in (found["owner"], found["app"], found["provisioner"], found["admin"]):
                connection.exec_driver_sql(f'DROP ROLE IF EXISTS "{role}"')

    clean()
    with engine.connect() as connection:
        connection.exec_driver_sql(
            f"CREATE ROLE {found['admin']} WITH LOGIN CREATEROLE CREATEDB PASSWORD 'admin-pw'"
        )
    try:
        yield found
    finally:
        clean()
        engine.dispose()


def _settings(database_urls: DatabaseUrls, names: dict[str, str], *, app_pw: str) -> Settings:
    def url(user: str, password: str, database: str) -> str:
        return with_database(database_urls.server, database, user=user, password=password)

    values: dict[str, object] = {
        "env": "dev",
        "control_plane_migration_url": url(names["owner"], "owner-pw", names["control"]),
        "platform_migration_url": url(names["owner"], "owner-pw", names["platform"]),
        "control_plane_database_url": url(names["app"], app_pw, names["control"]),
        "platform_database_url": url(names["app"], app_pw, names["platform"]),
        "tenant_cluster_direct_url": url(names["provisioner"], "prov-pw", "postgres"),
        "secret_store": "local",
    }
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_an_administrator_without_superuser_sets_up_the_server(
    database_urls: DatabaseUrls, names: dict[str, str]
) -> None:
    admin = with_database(
        database_urls.server, "postgres", user=names["admin"], password="admin-pw"
    )
    bootstrap(_settings(database_urls, names, app_pw="app-pw-1"), admin)
    # Again, with a new app password: it is updated, nothing else changes.
    bootstrap(_settings(database_urls, names, app_pw="app-pw-2"), admin)

    check = create_engine(with_database(database_urls.server, "postgres"), poolclass=pool.NullPool)
    try:
        with check.connect() as connection:
            roles = {
                row.rolname: row
                for row in connection.execute(
                    text(
                        "SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolbypassrls"
                        " FROM pg_roles WHERE rolname = ANY(:names)"
                    ),
                    {"names": [names["owner"], names["app"], names["provisioner"]]},
                )
            }
            owners = {
                row.datname: row.rolname
                for row in connection.execute(
                    text(
                        "SELECT d.datname, r.rolname FROM pg_database d"
                        " JOIN pg_roles r ON r.oid = d.datdba WHERE d.datname = ANY(:names)"
                    ),
                    {"names": [names["control"], names["platform"]]},
                )
            }
    finally:
        check.dispose()
    owner, app, provisioner = (roles[names[key]] for key in ("owner", "app", "provisioner"))
    assert not any(row.rolsuper for row in (owner, app, provisioner))
    assert owner.rolcreatedb and not owner.rolcreaterole
    assert not app.rolcreatedb and not app.rolbypassrls
    assert provisioner.rolcreatedb and provisioner.rolcreaterole and not provisioner.rolbypassrls
    assert owners == {names["control"]: names["owner"], names["platform"]: names["owner"]}

    # The app role signs in with the new password only.
    app_url = with_database(
        database_urls.server, names["control"], user=names["app"], password="app-pw-2"
    )
    signed_in = create_engine(app_url, poolclass=pool.NullPool)
    try:
        with signed_in.connect() as connection:
            assert connection.execute(text("SELECT current_user")).scalar() == names["app"]
    finally:
        signed_in.dispose()


def test_hydra_gets_its_own_role_and_database(
    database_urls: DatabaseUrls, names: dict[str, str]
) -> None:
    role, database = f"{names['admin']}_hydra", f"{names['control']}_hydra"
    admin = with_database(
        database_urls.server, "postgres", user=names["admin"], password="admin-pw"
    )
    server = create_engine(
        with_database(database_urls.server, "postgres"),
        poolclass=pool.NullPool,
        isolation_level="AUTOCOMMIT",
    )
    try:
        for password in ("hydra-pw-1", "hydra-pw-2"):  # again: the password is updated
            dsn = with_database(database_urls.server, database, user=role, password=password)
            bootstrap_hydra(dsn.replace("postgresql+psycopg://", "postgres://", 1), admin)
        with server.connect() as connection:
            found = connection.execute(
                text(
                    "SELECT r.rolsuper, r.rolcreatedb, r.rolcreaterole, d.datname IS NOT NULL"
                    " AS owns FROM pg_roles r LEFT JOIN pg_database d"
                    " ON d.datdba = r.oid AND d.datname = :d WHERE r.rolname = :r"
                ),
                {"r": role, "d": database},
            ).one()
        assert (found.rolsuper, found.rolcreatedb, found.rolcreaterole) == (False, False, False)
        assert found.owns
        signed_in = create_engine(
            with_database(database_urls.server, database, user=role, password="hydra-pw-2"),
            poolclass=pool.NullPool,
        )
        try:
            with signed_in.connect() as connection:
                assert connection.execute(text("SELECT current_user")).scalar() == role
        finally:
            signed_in.dispose()
    finally:
        with server.connect() as connection:
            connection.exec_driver_sql(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
            connection.exec_driver_sql(f'DROP ROLE IF EXISTS "{role}"')
        server.dispose()


def test_one_role_with_two_passwords_is_refused(
    database_urls: DatabaseUrls, names: dict[str, str]
) -> None:
    settings = _settings(database_urls, names, app_pw="app-pw")
    settings.platform_database_url = with_database(
        database_urls.server, names["platform"], user=names["app"], password="other"
    )
    admin = with_database(
        database_urls.server, "postgres", user=names["admin"], password="admin-pw"
    )
    with pytest.raises(SystemExit, match="configured twice"):
        bootstrap(settings, admin)
