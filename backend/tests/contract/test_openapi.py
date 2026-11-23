"""The exported OpenAPI document matches the FastAPI application."""

import json
from pathlib import Path

from connect.hosts.api.app import create_app

ROOT = Path(__file__).resolve().parents[3]


async def test_openapi_snapshot() -> None:
    document = json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))
    assert (create_app()).openapi() == document
