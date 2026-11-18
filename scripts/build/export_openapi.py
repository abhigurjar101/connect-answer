"""Write contracts/openapi.json from the FastAPI application."""

import json
from pathlib import Path

from connect.hosts.api.app import create_app


def main() -> None:
    root = Path(__file__).resolve().parents[2]
    destination = root / "contracts" / "openapi.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    document = (create_app()).openapi()
    destination.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
