"""`connect-workflow-worker` (blueprint 08 §1, §9).

No workflow is defined yet: the SQL-leased runtime is built with the first short flow that
needs it (blueprint 02 §2.4), and Temporal only for a multi-day one. Until then the host runs,
reports healthy, and leases nothing, so the deployment and its probes are already in place.
"""

import asyncio

import structlog

from connect.hosts.continuous_worker.main import shared_databases_ready
from connect.platform.config.settings import Settings, load_settings
from connect.platform.observability.health_server import start_health_server
from connect.platform.observability.logging import configure_logging

log = structlog.get_logger()


async def run(settings: Settings) -> None:
    start_health_server(settings.health_port, lambda: shared_databases_ready(settings))
    log.info("workflow_worker.started", definitions=0)
    # Nothing to lease yet: stay up (and healthy) until the process is stopped.
    await asyncio.Event().wait()


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    asyncio.run(run(settings))
