"""`connect-intelligence` (blueprint 02 §2.7, 08 §1): optional, 0 replicas until enabled.

It has no database and is reached only by the workers. No OCR or embedding route exists yet;
the host and its probes are here so it can be switched on when the first document feature
needs it.
"""

import uvicorn
from fastapi import FastAPI

from connect.platform.config.settings import load_settings
from connect.platform.observability.logging import configure_logging


def create_app() -> FastAPI:
    app = FastAPI(title="Connect Answer intelligence", version="0.1.0", openapi_url=None)

    @app.get("/health/live")
    @app.get("/health/ready")
    @app.get("/health/startup")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    uvicorn.run(create_app(), host="0.0.0.0", port=settings.http_port or 8020)
