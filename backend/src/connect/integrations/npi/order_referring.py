"""CMS's public "Order and Referring" file: the practitioners enrolled in Medicare (PECOS)
who may order or refer, and for what.

The file is a CSV with the columns `NPI`, `LAST_NAME`, `FIRST_NAME`, `PARTB`, `DME`,
`HHA`, `PMD` and `HOSPICE`, each eligibility a `Y` or `N`. CMS publishes it on data.cms.gov
and refreshes it about twice a week. A practitioner may order DMEPOS when the NPI is in the
file with `DME` = `Y`.

The source is a path to a downloaded copy, or an https URL to it. It is read once and kept
for `REFRESH_HOURS`; only the rows with `DME` = `Y` are kept, by NPI. Nothing about a
patient is ever sent: the file is fetched whole.
"""

from __future__ import annotations

import csv
import io
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path

import httpx
import structlog

from connect.integrations.npi.nppes import SWITCHED_OFF
from connect.integrations.ports import NotConnected, OrderingEnrollment, OutsideSystemError

_log = structlog.get_logger()

REFRESH_HOURS = 24.0
TIMEOUT_SECONDS = 120.0
SOURCE_LABEL = "CMS Order and Referring file"


def dme_eligible(rows: Iterable[dict[str, str]]) -> dict[str, tuple[str, str]]:
    """The NPIs that may order DMEPOS, with the first and last name the file gives."""
    found: dict[str, tuple[str, str]] = {}
    for row in rows:
        clean = {str(key).strip().upper(): str(value or "").strip() for key, value in row.items()}
        npi = clean.get("NPI", "")
        if len(npi) != 10 or not npi.isdigit():
            continue
        if clean.get("DME", "").upper() != "Y":
            continue
        found[npi] = (clean.get("FIRST_NAME", "").title(), clean.get("LAST_NAME", "").title())
    return found


class OrderReferringFile:
    """`PractitionerEnrollment` from the Order and Referring file."""

    def __init__(
        self,
        source: str,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._source = source.strip()
        self._transport = transport
        self._clock = clock
        self._lock = threading.Lock()
        self._rows: dict[str, tuple[str, str]] | None = None
        self._loaded_at = 0.0

    @property
    def configured(self) -> bool:
        return bool(self._source)

    def _text(self) -> str:
        if not self._source:
            raise NotConnected("No Order and Referring file is set.")
        if self._source.startswith(("https://", "http://")):
            try:
                with httpx.Client(timeout=TIMEOUT_SECONDS, transport=self._transport) as client:
                    response = client.get(self._source, follow_redirects=True)
            except httpx.HTTPError as error:
                raise OutsideSystemError(
                    "The Order and Referring file could not be fetched."
                ) from (error)
            if response.status_code != 200:
                raise OutsideSystemError(
                    f"The Order and Referring file answered {response.status_code}."
                )
            return response.text
        path = Path(self._source)
        if not path.is_file():
            raise NotConnected("The Order and Referring file is not where the setting says.")
        return path.read_text(encoding="utf-8-sig")

    def _eligible(self) -> dict[str, tuple[str, str]]:
        with self._lock:
            fresh = self._clock() - self._loaded_at < REFRESH_HOURS * 3600
            if self._rows is not None and fresh:
                return self._rows
            rows = dme_eligible(csv.DictReader(io.StringIO(self._text())))
            if not rows:
                raise OutsideSystemError("The Order and Referring file has no DME rows.")
            self._rows, self._loaded_at = rows, self._clock()
            _log.info("order_referring.loaded", rows=len(rows))
            return rows

    def ordering(self, npi: str) -> OrderingEnrollment:
        number = "".join(ch for ch in npi if ch.isdigit())
        found = self._eligible().get(number)
        if found is None:
            return OrderingEnrollment(number, False, source=SOURCE_LABEL)
        return OrderingEnrollment(number, True, found[0], found[1], SOURCE_LABEL)


class OrderReferringApi:
    """`PractitionerEnrollment` from CMS's data API for the same file, one NPI at a time.

        GET {url}?filter[NPI]=<npi>   ->   [] or [{"NPI", "LAST_NAME", "FIRST_NAME", "DME", ...}]

    The umbrella dataset always serves CMS's latest release (each release otherwise has its
    own download address), so nothing goes stale. Only the practitioner's NPI is sent. An
    answer is kept for `REFRESH_HOURS`. Proven live on 1 December 2026."""

    def __init__(
        self,
        url: str,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._url = url.strip()
        self._transport = transport
        self._clock = clock
        self._lock = threading.Lock()
        self._kept: dict[str, tuple[float, OrderingEnrollment]] = {}

    @property
    def configured(self) -> bool:
        return bool(self._url)

    def ordering(self, npi: str) -> OrderingEnrollment:
        number = "".join(ch for ch in npi if ch.isdigit())
        with self._lock:
            kept = self._kept.get(number)
            if kept is not None and self._clock() - kept[0] < REFRESH_HOURS * 3600:
                return kept[1]
        if len(number) != 10:
            return OrderingEnrollment(number, False, source=SOURCE_LABEL)
        try:
            with httpx.Client(timeout=30.0, transport=self._transport) as client:
                response = client.get(self._url, params={"filter[NPI]": number})
        except httpx.HTTPError as error:
            raise OutsideSystemError("CMS's Order and Referring data could not be reached.") from (
                error
            )
        if response.status_code != 200:
            raise OutsideSystemError(
                f"CMS's Order and Referring data answered {response.status_code}."
            )
        try:
            rows = response.json()
        except ValueError:
            raise OutsideSystemError(
                "CMS's Order and Referring answer could not be read."
            ) from None
        if not isinstance(rows, list):
            raise OutsideSystemError("CMS's Order and Referring answer was not a list.")
        found = dme_eligible(row for row in rows if isinstance(row, dict))  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        names = found.get(number)
        answer = (
            OrderingEnrollment(number, True, names[0], names[1], SOURCE_LABEL)
            if names
            else OrderingEnrollment(number, False, source=SOURCE_LABEL)
        )
        with self._lock:
            self._kept[number] = (self._clock(), answer)
        return answer


def build_order_referring(source: str) -> OrderReferringFile | OrderReferringApi | None:
    """The adapter, or None when no source is set: the check then shows "Not checked". A
    CMS data API address is asked one NPI at a time; anything else is read as the file."""
    source = source.strip()
    if source.lower() in SWITCHED_OFF:
        return None
    if "/data-api/" in source:
        return OrderReferringApi(source)
    return OrderReferringFile(source)
