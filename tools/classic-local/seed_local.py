"""Local only: new throwaway databases with one organization and one owner, so the classic
screens can be opened on localhost without the sign-in servers.

    uv run python tools/classic-local/seed_local.py [--server URL] [--prefix NAME]

It creates `<prefix>_control`, `<prefix>_platform` and `<prefix>_template`, applies the three
migration lines, registers one organization with its own database, and writes the settings
for the API to `.local/classic-local.env` (the folder is not committed). Synthetic data
only. Run it again to start from nothing. Never point it at a shared server.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "tests"))

from sqlalchemy import create_engine, text  # noqa: E402
from testsupport import (  # noqa: E402
    APP_PASSWORD,
    APP_ROLE,
    CLUSTER_CODE,
    TENANT_PASSWORD,
    TENANT_ROLE,
    DatabaseUrls,
    TenantDatabases,
    app_url_for,
    ensure_role,
    prepare_template,
    psycopg_url,
    recreate_database,
    run_line,
    with_database,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OWNER = UUID("33333333-3333-4333-8333-333333333333")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", default="postgresql+psycopg://connect:connect@127.0.0.1:5432/postgres")
    parser.add_argument("--prefix", default="classic")
    args = parser.parse_args()
    server = psycopg_url(args.server)
    if "127.0.0.1" not in server and "localhost" not in server:
        raise SystemExit("this only runs against a database server on this machine")
    prefix = args.prefix
    ensure_role(server, APP_ROLE, APP_PASSWORD, "NOSUPERUSER NOBYPASSRLS")
    ensure_role(server, TENANT_ROLE, TENANT_PASSWORD, "NOSUPERUSER NOBYPASSRLS")
    control, platform_db, template = f"{prefix}_control", f"{prefix}_platform", f"{prefix}_template"
    for name in (control, platform_db):
        recreate_database(server, name)
    admin = with_database(server, control)
    platform_admin = with_database(server, platform_db)
    run_line("control_plane", admin)
    run_line("platform", platform_admin)
    prepare_template(server, template)
    engine = create_engine(admin)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenant_cluster (id, code, region, postgres_endpoint_ref,"
                " pgbouncer_txn_endpoint_ref) VALUES (gen_random_uuid(), :code, 'local', :d, :p)"
            ),
            {
                "code": CLUSTER_CODE,
                "d": f"clusters/{CLUSTER_CODE}/direct",
                "p": f"clusters/{CLUSTER_CODE}/pooled",
            },
        )
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at, updated_at,"
                " organization_type, lifecycle_status) VALUES (:id, 'Example Medical Supply',"
                " 'example-medical-supply', true, now(), now(), 'business', 'active')"
            ),
            {"id": TENANT},
        )
    engine.dispose()
    local = ROOT / ".local"
    local.mkdir(exist_ok=True)
    secrets = local / "classic-local-secrets.json"
    secrets.write_text(
        json.dumps({"platform/field-kek": base64.b64encode(os.urandom(32)).decode("ascii")}),
        encoding="utf-8",
    )
    urls = DatabaseUrls(
        server=server,
        prefix=prefix,
        admin=admin,
        app=app_url_for(admin),
        platform_admin=platform_admin,
        platform_app=app_url_for(platform_admin),
        secrets_path=secrets.as_posix(),
    )
    databases = TenantDatabases(urls, template)
    databases.provision(TENANT)
    databases.set_role(TENANT, OWNER, "owner")
    settings = {
        "CONNECT_ENV": "local",
        "CONNECT_AUTH_DEV_BYPASS": "true",
        "CONNECT_DATABASE_URL": urls.app,
        "CONNECT_DATABASE_MIGRATION_URL": urls.admin,
        "CONNECT_CONTROL_PLANE_DATABASE_URL": urls.app,
        "CONNECT_CONTROL_PLANE_MIGRATION_URL": urls.admin,
        "CONNECT_PLATFORM_DATABASE_URL": urls.platform_app,
        "CONNECT_PLATFORM_MIGRATION_URL": urls.platform_admin,
        "CONNECT_TENANT_CLUSTER_CODE": CLUSTER_CODE,
        "CONNECT_TENANT_CLUSTER_DIRECT_URL": with_database(server, "postgres"),
        "CONNECT_TENANT_CLUSTER_POOLED_URL": urls.settings().tenant_cluster_pooled_url,
        "CONNECT_SECRET_STORE": "local",
        "CONNECT_LOCAL_SECRET_STORE_PATH": secrets.as_posix(),
        "CONNECT_HTTP_PORT": "8101",
    }
    target = local / "classic-local.env"
    target.write_text("".join(f"{key}={value}\n" for key, value in settings.items()), encoding="utf-8")
    print(f"ready: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
