"""`connect-hl7-listener`: takes the HL7 v2 messages partners send over MLLP.

Each active HL7 connection that takes messages and names a `listen_port` in its settings
is listened for on that port (one connection per port; a second one naming a taken port
is passed over and logged). The list is read from every active organization at start and
again every 5 minutes, so a connection turned on or off is picked up without a restart.

A message is kept in the organization's own database (`IntegrationService.accept_hl7`,
once per control id) and committed before its acknowledgement is sent; it is then applied
in a second transaction, and anything unclear goes to a person. A message that cannot be
applied now is applied by the `receive-partner-feeds` job.

TLS: the listener's certificate is the secret `integrations/hl7/listener`. Without it the
listener takes plain TCP only on a developer's machine or in `dev`; anywhere else it does
not start. Health endpoints are on `CONNECT_HEALTH_PORT`. Nothing here logs a message.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import ssl
from dataclasses import dataclass
from uuid import UUID

import structlog
from sqlalchemy import text

from connect.composition.integrations.wiring import integration_services
from connect.integrations.hl7.mllp import Handler, serve
from connect.integrations.hl7.secrets import SecretStoreHl7Secrets, server_context
from connect.modules.integrations.domain.results import hl7_settings
from connect.platform.common.errors import ValidationError
from connect.platform.config.settings import Settings, load_settings
from connect.platform.observability.health_server import start_health_server
from connect.platform.observability.logging import configure_logging
from connect.platform.persistence.databases import build_secret_store, get_databases
from connect.platform.persistence.engine import get_sessionmaker
from connect.platform.tenancy.context import apply_session_context

log = structlog.get_logger(__name__)

REFRESH_SECONDS = 300


@dataclass(frozen=True, slots=True)
class Listening:
    tenant_id: UUID
    connection_id: UUID
    port: int


async def _tenants(settings: Settings) -> list[UUID]:
    session = get_sessionmaker(settings)()
    try:
        await apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        found = await session.scalars(text("SELECT id FROM tenants WHERE status = 'active'"))
        return list(found)
    finally:
        await session.rollback()
        await session.close()


async def wanted(settings: Settings) -> dict[int, Listening]:
    """Each port and the one connection that listens on it."""
    services = integration_services(settings)
    found: dict[int, Listening] = {}
    for tenant_id in await _tenants(settings):
        try:
            async with get_databases(settings).tenant(tenant_id, role="worker") as session:
                for connection in await services(session).connections_listening(tenant_id):
                    try:
                        port = hl7_settings(connection.settings).listen_port
                    except ValidationError:
                        continue
                    if port in found:
                        log.warning("hl7.port_taken", port=port, connection_id=str(connection.id))
                        continue
                    found[port] = Listening(tenant_id, connection.id, port)
                await session.rollback()
        except Exception:
            log.warning("hl7.tenant_unreadable", tenant_id=str(tenant_id))
    return found


def handler(settings: Settings, listening: Listening) -> Handler:
    services = integration_services(settings)

    async def handle(message: str, _address: str) -> str:
        databases = get_databases(settings)
        async with databases.tenant(listening.tenant_id, role="worker") as session:
            try:
                service = services(session)
                answer = await service.accept_hl7(
                    listening.tenant_id, listening.connection_id, message
                )
                message_id = await service.accepted_id(
                    listening.tenant_id, listening.connection_id, message
                )
                await session.commit()
            except Exception:
                await session.rollback()
                raise
        if message_id is not None:
            async with databases.tenant(listening.tenant_id, role="worker") as session:
                try:
                    await services(session).process(listening.tenant_id, message_id)
                    await session.commit()
                except Exception:
                    await session.rollback()
                    log.warning("hl7.work_later", message_id=str(message_id))
        return answer

    return handle


def tls_context(settings: Settings) -> ssl.SSLContext | None:
    found = SecretStoreHl7Secrets(build_secret_store(settings)).listener()
    if found is not None:
        return server_context(*found)
    if settings.env in ("local", "dev"):
        log.warning("hl7.listening_without_tls")
        return None
    raise RuntimeError("the HL7 listener has no certificate (secret integrations/hl7/listener)")


async def run(settings: Settings, host: str) -> None:
    async def ready() -> bool:
        return True

    start_health_server(settings.health_port, ready)
    tls = tls_context(settings)
    servers: dict[int, tuple[Listening, asyncio.Server]] = {}
    while True:
        try:
            now = await wanted(settings)
        except Exception:
            log.warning("hl7.refresh_failed")
            now = {port: listening for port, (listening, _s) in servers.items()}
        for port in list(servers):
            if now.get(port) != servers[port][0]:
                _old, server = servers.pop(port)
                server.close()
                await server.wait_closed()
        for port, listening in now.items():
            if port not in servers:
                try:
                    server = await serve(host, port, handler(settings, listening), tls=tls)
                except OSError:
                    log.warning("hl7.port_unavailable", port=port)
                    continue
                servers[port] = (listening, server)
        await asyncio.sleep(REFRESH_SECONDS)


def main() -> None:
    parser = argparse.ArgumentParser(description="Take HL7 v2 messages partners send by MLLP.")
    parser.add_argument(
        "--host",
        default=os.environ.get("CONNECT_HL7_LISTEN_HOST", "0.0.0.0"),
        help="the address to listen on (all of the container's by default)",
    )
    arguments = parser.parse_args()
    settings = load_settings()
    configure_logging(settings)
    asyncio.run(run(settings, arguments.host))


if __name__ == "__main__":
    main()
