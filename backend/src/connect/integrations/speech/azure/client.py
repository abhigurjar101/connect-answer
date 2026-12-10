"""Azure AI Speech adapter for the speech-to-text port (Scribe).

Uses the fast transcription API of one Speech resource in our own Azure subscription:
`POST {endpoint}/speechtotext/transcriptions:transcribe?api-version=2024-11-15` with the
resource's key, the recording as a multipart file and a definition that asks for two
voices told apart (diarization). The answer's phrases become `SpokenLine`s with the
service's speaker number; which number is the clinician is decided by Scribe, and the
clinician can flip any line.

Without an endpoint and a key the adapter says it is not set up and sends nothing. Errors
and logs name the failure and the HTTP status only: never the key, the audio or the words.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any, cast
from urllib.parse import urlsplit

import httpx
import structlog

from connect.integrations.ports import NoAnswer, NotConnected, SpokenLine

_log = structlog.get_logger()

API_VERSION = "2024-11-15"
_TIMEOUT_SECONDS = 600.0
NOT_SET_UP = "Speech to text is not set up on this server yet. Type or paste the conversation."


def clean_endpoint(value: str) -> str:
    """The resource address without a trailing slash, or "" when it is not usable. Only
    https is accepted, so the key is never sent in the clear."""
    parts = urlsplit(value.strip())
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return ""
    return f"https://{parts.netloc}".rstrip("/")


def lines_of(answer: object) -> list[SpokenLine]:
    """The phrases of a fast transcription answer, in order. A malformed phrase is left out,
    never repaired."""
    if not isinstance(answer, dict):
        raise NoAnswer("The speech service gave an answer that could not be read.")
    phrases = cast(dict[str, Any], answer).get("phrases")
    if not isinstance(phrases, list):
        return []
    found: list[SpokenLine] = []
    for raw in cast(list[Any], phrases):
        if not isinstance(raw, dict):
            continue
        phrase = cast(dict[str, Any], raw)
        text = phrase.get("text")
        offset = phrase.get("offsetMilliseconds", 0)
        speaker = phrase.get("speaker", 0)
        if not isinstance(text, str) or not text.strip():
            continue
        found.append(
            SpokenLine(
                speaker=speaker
                if isinstance(speaker, int) and not isinstance(speaker, bool)
                else 0,
                text=text.strip(),
                offset_ms=offset if isinstance(offset, int) and not isinstance(offset, bool) else 0,
            )
        )
    found.sort(key=lambda line: line.offset_ms)
    return found


class AzureSpeechToText:
    def __init__(
        self,
        *,
        endpoint: str,
        api_key: str,
        locale: str = "en-US",
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._endpoint = clean_endpoint(endpoint)
        self._key = api_key.strip()
        self._locale = locale
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._endpoint and self._key)

    def transcribe(
        self, *, audio: bytes, content_type: str, locales: Sequence[str] = ()
    ) -> Sequence[SpokenLine]:
        if not self.configured:
            raise NotConnected(NOT_SET_UP)
        # More than one locale lets the service pick the language of each phrase (a visit in
        # two languages); none keeps the adapter's own locale.
        spoken = [code.strip() for code in locales if code.strip()] or [self._locale]
        definition = {
            "locales": list(dict.fromkeys(spoken)),
            "diarization": {"enabled": True, "maxSpeakers": 2},
        }
        try:
            with httpx.Client(timeout=_TIMEOUT_SECONDS, transport=self._transport) as client:
                response = client.post(
                    f"{self._endpoint}/speechtotext/transcriptions:transcribe",
                    params={"api-version": API_VERSION},
                    headers={"Ocp-Apim-Subscription-Key": self._key},
                    files={
                        "audio": ("session", audio, content_type or "application/octet-stream"),
                        "definition": (None, json.dumps(definition), "application/json"),
                    },
                )
        except httpx.HTTPError as error:
            _log.warning("speech.transcribe_failed", reason=type(error).__name__)
            raise NoAnswer("The speech service did not answer. Try again in a minute.") from error
        if response.status_code in (401, 403):
            _log.warning("speech.transcribe_refused", status=response.status_code)
            raise NotConnected("The speech service refused the key. Ask your administrator.")
        if response.status_code >= 400:
            _log.warning("speech.transcribe_failed", status=response.status_code)
            raise NoAnswer("The speech service did not answer. Try again in a minute.")
        try:
            answer: object = response.json()
        except ValueError as error:
            raise NoAnswer("The speech service gave an answer that could not be read.") from error
        return lines_of(answer)
