"""Create or update the Connect Answer website voice assistant in Vapi.

Run from the repository root:

    uv run python scripts/vapi/create_concierge_assistant.py

It reads CONNECT_VAPI_API_KEY from `.env`. With CONNECT_VAPI_CONCIERGE_ASSISTANT_ID set it
updates that assistant, otherwise it creates one and prints its id. Add `--write-env` to
append the new id to `.env`. It prints no secrets and touches no other assistant.
"""

import sys
from pathlib import Path

import httpx

from connect.ai.prompts.voice_concierge import voice_concierge_system_prompt
from connect.modules.concierge.domain.voice_call import opening_line
from connect.platform.config.settings import load_settings

BASE_URL = "https://api.vapi.ai"
ASSISTANT_NAME = "Connect Answer website assistant"
# Smaller first, then the model the account is already known to accept.
MODELS = ("gpt-4.1-mini", "gpt-4.1")


def payload(model: str) -> dict[str, object]:
    return {
        "name": ASSISTANT_NAME,
        "firstMessageMode": "assistant-speaks-first",
        "firstMessage": opening_line(""),
        "model": {
            "provider": "openai",
            "model": model,
            "temperature": 0.4,
            "messages": [{"role": "system", "content": voice_concierge_system_prompt()}],
        },
        "voice": {"provider": "vapi", "voiceId": "Elliot"},
        "endCallFunctionEnabled": True,
        "endCallMessage": "Thanks for your time. Goodbye.",
        "maxDurationSeconds": 300,
        "artifactPlan": {"recordingEnabled": False},
    }


def main() -> int:
    settings = load_settings()
    if not settings.vapi_api_key:
        print("CONNECT_VAPI_API_KEY is not set in .env.")
        return 1
    headers = {"Authorization": f"Bearer {settings.vapi_api_key}"}
    existing = settings.vapi_concierge_assistant_id
    with httpx.Client(timeout=30, headers=headers) as client:
        for model in MODELS:
            if existing:
                response = client.patch(f"{BASE_URL}/assistant/{existing}", json=payload(model))
            else:
                response = client.post(f"{BASE_URL}/assistant", json=payload(model))
            if response.status_code < 300:
                break
            print(f"{model}: HTTP {response.status_code} {response.text[:300]}")
        else:
            return 1
    assistant_id = response.json()["id"]
    print(f"{'Updated' if existing else 'Created'} assistant {assistant_id} using {model}.")
    if "--write-env" in sys.argv and not existing:
        with Path(".env").open("a", encoding="utf-8") as env_file:
            env_file.write(f"\nCONNECT_VAPI_CONCIERGE_ASSISTANT_ID={assistant_id}\n")
        print("Added CONNECT_VAPI_CONCIERGE_ASSISTANT_ID to .env.")
    elif not existing:
        print(f"Add this to .env: CONNECT_VAPI_CONCIERGE_ASSISTANT_ID={assistant_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
