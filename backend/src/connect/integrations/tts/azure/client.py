"""Azure AI Speech text to speech adapter for the text to speech port (Scribe).

`POST {endpoint}/cognitiveservices/v1` with SSML, the resource's key, `Content-Type:
application/ssml+xml` and an mp3 output format. The endpoint is the North America address
(for example `https://eastus.tts.speech.microsoft.com`) so patient text stays in US regions.

Without an endpoint and a key the adapter says it is not set up and sends nothing. Errors and
logs name the failure, the HTTP status and sizes only: never the key, the text or the audio
(the text may hold PHI). The text is escaped before it goes into the SSML.
"""

from __future__ import annotations

import re
from xml.sax.saxutils import escape

import httpx
import structlog

from connect.integrations.ports import NoAnswer, NotConnected
from connect.integrations.speech.azure.client import clean_endpoint

_log = structlog.get_logger()

OUTPUT_FORMAT = "audio-24khz-48kbitrate-mono-mp3"
CONTENT_TYPE = "audio/mpeg"
_TIMEOUT_SECONDS = 120.0
NOT_SET_UP = "Text to speech is not set up on this server yet."
# `es-US-PalomaNeural`, or a dialect voice such as `zh-CN-henan-YundengNeural`.
_VOICE = re.compile(r"^[A-Za-z]{2,3}-[A-Za-z0-9]{2,8}(-[A-Za-z0-9]+){1,2}$")
# XML 1.0 cannot carry most control characters, even escaped.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def ssml_of(text: str, voice: str) -> str:
    """The SSML for `text` read by `voice`. The text is escaped; the voice must look like a
    voice name (`es-US-PalomaNeural`, or a dialect voice), which also gives the SSML's language."""
    if not _VOICE.match(voice):
        raise NotConnected("There is no voice set up for this language.")
    language = "-".join(voice.split("-")[:2])
    body = escape(_CONTROL.sub(" ", text))
    return (
        f"<speak version='1.0' xml:lang='{language}' xmlns='http://www.w3.org/2001/10/synthesis'>"
        f"<voice name='{voice}'>{body}</voice></speak>"
    )


class AzureTextToSpeech:
    def __init__(
        self,
        *,
        endpoint: str,
        api_key: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._endpoint = clean_endpoint(endpoint)
        self._key = api_key.strip()
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._endpoint and self._key)

    def speak(self, *, text: str, voice: str) -> bytes:
        if not self.configured:
            raise NotConnected(NOT_SET_UP)
        ssml = ssml_of(text, voice)
        try:
            with httpx.Client(timeout=_TIMEOUT_SECONDS, transport=self._transport) as client:
                response = client.post(
                    f"{self._endpoint}/cognitiveservices/v1",
                    headers={
                        "Ocp-Apim-Subscription-Key": self._key,
                        "Content-Type": "application/ssml+xml",
                        "X-Microsoft-OutputFormat": OUTPUT_FORMAT,
                        "User-Agent": "connect-answer",
                    },
                    content=ssml.encode("utf-8"),
                )
        except httpx.HTTPError as error:
            _log.warning("tts.failed", reason=type(error).__name__)
            raise NoAnswer("The speech service did not answer. Try again in a minute.") from error
        if response.status_code in (401, 403):
            _log.warning("tts.refused", status=response.status_code)
            raise NotConnected("The speech service refused the key. Ask your administrator.")
        if response.status_code >= 400:
            _log.warning("tts.failed", status=response.status_code)
            raise NoAnswer("The speech service did not answer. Try again in a minute.")
        if not response.content:
            raise NoAnswer("The speech service gave no audio.")
        _log.info("tts.done", characters=len(text), bytes=len(response.content))
        return response.content
