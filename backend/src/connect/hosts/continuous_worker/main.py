"""`connect-continuous-worker` (blueprint 08 §1): the outbox dispatcher and the provisioner,
with health endpoints on `CONNECT_HEALTH_PORT` (8081)."""

from sqlalchemy import text

from connect.hosts.worker.main import run_forever
from connect.platform.config.settings import Settings, load_settings
from connect.platform.observability.health_server import start_health_server
from connect.platform.observability.logging import configure_logging
from connect.platform.persistence.databases import get_databases


def shared_databases_ready(settings: Settings) -> bool:
    """The control plane and the platform database answer; never a tenant database."""
    databases = get_databases(settings)
    for factory in (databases.control_plane, databases.platform):
        with factory() as session:
            session.execute(text("SELECT 1"))
    return True


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    start_health_server(settings.health_port, lambda: shared_databases_ready(settings))
    run_forever(settings)
