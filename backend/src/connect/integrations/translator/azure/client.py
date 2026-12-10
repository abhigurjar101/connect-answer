"""Azure AI Translator adapter for the text translation port (Scribe).

`POST {endpoint}/translate?api-version=3.0&to=..[&from=..]` with the resource's key, the
resource's region (the key belongs to a multi-service resource) and a JSON body of
`[{"Text": "..."}]`. The endpoint is the North America address so patient text stays in US
regions. The answer has one entry per text, each with its translations.

Without an endpoint and a key the adapter says it is not set up and sends nothing. Errors
and logs name the failure and the HTTP status only: never the key, the text or its
translation (the text may hold PHI).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, cast

import httpx
import structlog

from connect.integrations.ports import NoAnswer, NotConnected
from connect.integrations.speech.azure.client import clean_endpoint

_log = structlog.get_logger()

API_VERSION = "3.0"
_TIMEOUT_SECONDS = 60.0
# The service takes at most 1000 texts and 50,000 characters in one request; stay well inside.
MAX_TEXTS_PER_REQUEST = 100
MAX_CHARS_PER_REQUEST = 20_000
NOT_SET_UP = "Translation is not set up on this server yet."
_UNREADABLE = "The translation service gave an answer that could not be read."
_NO_ANSWER = "The translation service did not answer. Try again in a minute."


def batches_of(texts: Sequence[str]) -> list[list[str]]:
    """The texts in order, grouped so no request is too big. A text is never split."""
    groups: list[list[str]] = []
    size = 0
    for text in texts:
        full = bool(groups) and (
            len(groups[-1]) >= MAX_TEXTS_PER_REQUEST or size + len(text) > MAX_CHARS_PER_REQUEST
        )
        if not groups or full:
            groups.append([])
            size = 0
        groups[-1].append(text)
        size += len(text)
    return groups


def _first_text(item: object) -> str | None:
    if not isinstance(item, dict):
        return None
    translations = cast(dict[str, Any], item).get("translations")
    if not isinstance(translations, list) or not translations:
        return None
    first = cast(list[Any], translations)[0]
    if not isinstance(first, dict):
        return None
    text = cast(dict[str, Any], first).get("text")
    return text if isinstance(text, str) else None


def translations_of(answer: object, expected: int) -> list[str]:
    """One translation per text, in order. An answer that does not match is refused, never
    repaired: a translation shown to a clinician must belong to the text beside it."""
    if not isinstance(answer, list) or len(cast(list[Any], answer)) != expected:
        raise NoAnswer(_UNREADABLE)
    found: list[str] = []
    for item in cast(list[Any], answer):
        text = _first_text(item)
        if text is None:
            raise NoAnswer(_UNREADABLE)
        found.append(text)
    return found


class AzureTranslator:
    def __init__(
        self,
        *,
        endpoint: str,
        api_key: str,
        region: str = "",
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._endpoint = clean_endpoint(endpoint)
        self._key = api_key.strip()
        self._region = region.strip()
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._endpoint and self._key)

    def translate(
        self, *, texts: Sequence[str], to: str, source: str | None = None
    ) -> Sequence[str]:
        if not self.configured:
            raise NotConnected(NOT_SET_UP)
        if not texts:
            return []
        params = {"api-version": API_VERSION, "to": to}
        if source:
            params["from"] = source
        headers = {"Ocp-Apim-Subscription-Key": self._key, "Content-Type": "application/json"}
        if self._region:
            headers["Ocp-Apim-Subscription-Region"] = self._region
        done: list[str] = []
        try:
            with httpx.Client(timeout=_TIMEOUT_SECONDS, transport=self._transport) as client:
                for group in batches_of(texts):
                    response = client.post(
                        f"{self._endpoint}/translate",
                        params=params,
                        headers=headers,
                        json=[{"Text": text} for text in group],
                    )
                    if response.status_code in (401, 403):
                        _log.warning("translator.refused", status=response.status_code)
                        raise NotConnected(
                            "The translation service refused the key. Ask your administrator."
                        )
                    if response.status_code >= 400:
                        _log.warning("translator.failed", status=response.status_code)
                        raise NoAnswer(_NO_ANSWER)
                    try:
                        answer: object = response.json()
                    except ValueError as error:
                        raise NoAnswer(_UNREADABLE) from error
                    done.extend(translations_of(answer, len(group)))
        except httpx.HTTPError as error:
            _log.warning("translator.failed", reason=type(error).__name__)
            raise NoAnswer(_NO_ANSWER) from error
        _log.info("translator.done", texts=len(texts))
        return done
