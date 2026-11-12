"""HTTP API process."""

import uvicorn

from connect.hosts.api.app import create_app
from connect.platform.config.settings import load_settings


def main() -> None:
    settings = load_settings()
    uvicorn.run(
        create_app(settings),
        host="0.0.0.0",
        port=8000,
        log_level=settings.log_level.lower(),
    )
