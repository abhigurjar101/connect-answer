"""Reading the words on a scanned document with Azure Document Intelligence.

The layout model returns every line with the corners of the box it sits in. Those become
positions as fractions of the page, so a value can be shown on the page it came from.
Each word also has a confidence; a line gets the lowest of the words inside it, so a value
read from a smudged line is known to be uncertain.

    POST {endpoint}/documentintelligence/documentModels/prebuilt-layout:analyze
    GET  the `Operation-Location` it answers with, until `succeeded` or `failed`

The barcodes add-on (`features=barcodes`) is asked for on the same call only when
`barcodes` is on, so a returned form's barcode is read with its words. Azure charges it as
an add-on, so it is off unless the platform setting turns it on. Without it the reference
printed under the barcode is still read from the words.

Nothing is kept by this adapter: the document goes out, the words come back.
"""

from __future__ import annotations

import base64
import time
from collections.abc import Callable, Mapping
from typing import Any, cast

import httpx

from connect.integrations.ports import (
    DocumentReadError,
    DocumentText,
    NotConnected,
    PageBox,
    PageContent,
    PageLine,
)

API_VERSION = "2024-11-30"
MODEL = "prebuilt-layout"
_TIMEOUT_SECONDS = 60.0


def _fraction(value: float, whole: float) -> float:
    return min(1.0, max(0.0, value / whole)) if whole > 0 else 0.0


def _span(raw: Any) -> tuple[int, int] | None:
    """A span as (start, end) in the document's text, or None when it is not usable."""
    if not isinstance(raw, Mapping):
        return None
    span = cast(Mapping[str, Any], raw)
    try:
        start, length = int(span.get("offset", -1)), int(span.get("length", 0))
    except TypeError, ValueError:
        return None
    return (start, start + length) if start >= 0 and length > 0 else None


def _words(raw: Mapping[str, Any]) -> list[tuple[tuple[int, int], float]]:
    """Each word's span and the reader's confidence in it. Words with no score are left out."""
    found: list[tuple[tuple[int, int], float]] = []
    for word in cast(list[Mapping[str, Any]], raw.get("words") or []):
        span, score = _span(word.get("span")), word.get("confidence")
        if span is not None and isinstance(score, int | float) and not isinstance(score, bool):
            found.append((span, min(1.0, max(0.0, float(score)))))
    return found


def _line_confidence(
    line: Mapping[str, Any], words: list[tuple[tuple[int, int], float]]
) -> float | None:
    """The lowest confidence among the words inside the line's spans. None when no word
    with a score falls inside it."""
    spans = [
        span
        for span in (_span(item) for item in cast(list[Any], line.get("spans") or []))
        if span is not None
    ]
    scores = [
        score
        for (start, end), score in words
        if any(start < stop and end > begin for begin, stop in spans)
    ]
    return min(scores) if scores else None


def _page(raw: Mapping[str, Any]) -> PageContent:
    width, height = float(raw.get("width") or 0), float(raw.get("height") or 0)
    words = _words(raw)
    lines: list[PageLine] = []
    for line in cast(list[Mapping[str, Any]], raw.get("lines") or []):
        text = str(line.get("content") or "").strip()
        corners = [float(value) for value in cast(list[Any], line.get("polygon") or [])]
        if not text or len(corners) < 8:
            continue
        across, down = corners[0::2], corners[1::2]
        lines.append(
            PageLine(
                text,
                PageBox(
                    left=_fraction(min(across), width),
                    top=_fraction(min(down), height),
                    right=_fraction(max(across), width),
                    bottom=_fraction(max(down), height),
                ),
                _line_confidence(line, words),
            )
        )
    return PageContent(number=int(raw.get("pageNumber") or 0), lines=tuple(lines))


def _barcodes(raw: Mapping[str, Any]) -> list[str]:
    """The values of the barcodes on a page, when the add-on found any."""
    found: list[str] = []
    for code in cast(list[Any], raw.get("barcodes") or []):
        if isinstance(code, Mapping):
            value = str(cast(Mapping[str, Any], code).get("value") or "").strip()
            if value:
                found.append(value)
    return found


class AzureDocumentReader:
    """Implements `DocumentReader`. `headers` gives the credentials for each call: a key,
    or a token from the workload's identity."""

    def __init__(
        self,
        *,
        endpoint: str,
        headers: Callable[[], Mapping[str, str]],
        client: httpx.Client | None = None,
        wait: Callable[[float], None] = time.sleep,
        poll_seconds: float = 1.5,
        max_polls: int = 80,
        barcodes: bool = False,
    ) -> None:
        self._endpoint = endpoint.strip().rstrip("/")
        # The paid barcodes add-on. Off by default.
        self._barcodes = barcodes
        self._headers = headers
        self._client = client
        self._wait = wait
        self._poll_seconds = poll_seconds
        self._max_polls = max_polls

    @property
    def barcodes(self) -> bool:
        """Whether the paid barcodes add-on is asked for."""
        return self._barcodes

    @property
    def configured(self) -> bool:
        return bool(self._endpoint)

    def _request(self, method: str, url: str, **options: Any) -> httpx.Response:
        try:
            if self._client is not None:
                return self._client.request(method, url, timeout=_TIMEOUT_SECONDS, **options)
            with httpx.Client() as client:
                return client.request(method, url, timeout=_TIMEOUT_SECONDS, **options)
        except httpx.HTTPError as exc:
            raise DocumentReadError("The document reader could not be reached.") from exc

    def read(self, *, data: bytes, content_type: str) -> DocumentText:
        if not self.configured:
            raise NotConnected("The document reader is not connected yet")
        started = self._request(
            "POST",
            f"{self._endpoint}/documentintelligence/documentModels/{MODEL}:analyze",
            params={
                "api-version": API_VERSION,
                **({"features": "barcodes"} if self._barcodes else {}),
            },
            headers={**self._headers(), "Content-Type": "application/json"},
            json={"base64Source": base64.b64encode(data).decode("ascii")},
        )
        if started.status_code in (401, 403):
            raise NotConnected("The document reader refused our credentials")
        where = started.headers.get("Operation-Location", "")
        if started.status_code != 202 or not where:
            raise DocumentReadError(
                f"The document reader refused the document ({started.status_code})."
            )
        for _ in range(self._max_polls):
            answer = self._request("GET", where, headers=dict(self._headers()))
            if answer.status_code != 200:
                raise DocumentReadError(f"The document reader failed ({answer.status_code}).")
            body = cast(Mapping[str, Any], answer.json())
            status = str(body.get("status") or "")
            if status == "succeeded":
                result = cast(Mapping[str, Any], body.get("analyzeResult") or {})
                pages = [
                    _page(page) for page in cast(list[Mapping[str, Any]], result.get("pages") or [])
                ]
                if not pages:
                    raise DocumentReadError("The document reader found no pages.")
                ordered = sorted(
                    cast(list[Mapping[str, Any]], result.get("pages") or []),
                    key=lambda page: int(page.get("pageNumber") or 0),
                )
                return DocumentText(
                    tuple(sorted(pages, key=lambda page: page.number)),
                    tuple(value for page in ordered for value in _barcodes(page)),
                )
            if status == "failed":
                raise DocumentReadError("The document reader could not read this document.")
            self._wait(self._poll_seconds)
        raise DocumentReadError("The document reader took too long.")
