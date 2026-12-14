"""Check that Sam's AI is connected, without printing any key.

    uv run python scripts/setup/check_ai.py

Reads the same settings the API reads (the repo's .env and CONNECT_* variables), says which
provider is chosen, and makes one tiny real call to confirm the key and deployment work.
"""

from __future__ import annotations

import sys

from connect.composition.ai.wiring import build_writer, outreach_provider
from connect.modules.outreach.application.ports import WriterError
from connect.platform.config.settings import load_settings


def main() -> int:
    settings = load_settings()
    provider = outreach_provider(settings)
    print(f"Provider: {provider}")
    if provider == "none":
        print(
            "No AI is configured. Set CONNECT_AZURE_OPENAI_ENDPOINT, CONNECT_AZURE_OPENAI_API_KEY "
            "and CONNECT_AZURE_OPENAI_DEPLOYMENT (or CONNECT_ANTHROPIC_API_KEY) in .env, then run "
            "this again."
        )
        half = [
            name
            for name, value in (
                ("CONNECT_AZURE_OPENAI_ENDPOINT", settings.azure_openai_endpoint),
                ("CONNECT_AZURE_OPENAI_API_KEY", settings.azure_openai_api_key),
                ("CONNECT_AZURE_OPENAI_DEPLOYMENT", settings.azure_openai_deployment),
            )
            if not value
        ]
        if len(half) == 3 and not settings.anthropic_api_key:
            return 1
        if len(half) < 3:
            print(f"Azure is half set up. Still missing: {', '.join(half)}")
            print("The endpoint must start with https://")
        return 1
    if provider == "azure":
        print(f"Endpoint: {settings.azure_openai_endpoint.strip()}")
        print(f"Deployment: {settings.azure_openai_deployment.strip()}")
        print(f"API version: {settings.azure_openai_api_version.strip()}")
    writer = build_writer(settings)
    assert writer is not None
    try:
        answer = writer.complete(
            system="Answer with one short word.", user="Say OK if you can read this."
        )
    except WriterError as error:
        print(f"The call failed: {error}")
        return 2
    print(f"The model answered: {answer.strip()[:80]}")
    print("AI is connected.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
