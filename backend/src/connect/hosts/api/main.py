"""`connect-api`: the HTTP API process.

Containers set `CONNECT_HTTP_PORT` (8080) and `CONNECT_HTTP_WORKERS`; uvicorn manages the
worker processes (decision D26). Locally it listens on 8000 with one worker.
"""

import uvicorn

from connect.platform.config.settings import load_settings


def main() -> None:
    settings = load_settings()
    uvicorn.run(
        "connect.hosts.api.app:create_app",
        factory=True,
        host="0.0.0.0",
        port=settings.http_port or 8000,
        workers=settings.http_workers,
        log_level=settings.log_level.lower(),
        timeout_keep_alive=5,
        limit_concurrency=256,
        # The app logs each request without its query string, which can hold a patient
        # link's signature, and decides itself which proxies to believe (http_guard).
        access_log=False,
        proxy_headers=False,
    )
