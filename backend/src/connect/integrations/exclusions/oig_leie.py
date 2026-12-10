"""The OIG's List of Excluded Individuals/Entities (LEIE), from its public download.

The OIG publishes the whole list as one CSV ("UPDATED.csv", refreshed monthly) with the
columns `LASTNAME`, `FIRSTNAME`, `MIDNAME`, `BUSNAME`, `GENERAL`, `SPECIALTY`, `UPIN`,
`NPI`, `DOB`, `ADDRESS`, `CITY`, `STATE`, `ZIP`, `EXCLTYPE`, `EXCLDATE`, `REINDATE`,
`WAIVERDATE` and `WVRSTATE`. Most older entries have no NPI ("0000000000").

The source is a path to a downloaded copy, or an https URL to it. It is read once and kept
for `REFRESH_HOURS`; the birth date and street address are never kept. Nothing is sent to
the OIG: the file is fetched whole and searched here.

A row matches by NPI when it gives the same NPI, or by name when it has no NPI and the same
first and last name (an organization: the same business name). A name match may be someone
else; every match is for a person to review, never a verdict.
"""

from __future__ import annotations

import csv
import io
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import httpx
import structlog

from connect.integrations.ports import (
    ExclusionAnswer,
    ExclusionEntry,
    ExclusionQuery,
    NotConnected,
    OutsideSystemError,
)

_log = structlog.get_logger()

REFRESH_HOURS = 24.0
TIMEOUT_SECONDS = 180.0
MAX_BYTES = 200 * 1024 * 1024
SOURCE = "oig_leie"
DEFAULT_URL = "https://oig.hhs.gov/exclusions/downloadables/UPDATED.csv"
SWITCHED_OFF = frozenset({"", "off", "none"})


def _key(*parts: str) -> str:
    return " ".join(" ".join(part.casefold().split()) for part in parts if part.strip())


def _npi(value: str) -> str:
    digits = "".join(ch for ch in value if ch.isdigit())
    return digits if len(digits) == 10 and digits != "0000000000" else ""


def _date(value: str) -> str:
    """`YYYYMMDD` as an ISO date; empty for "00000000" or anything else."""
    text = value.strip()
    if len(text) != 8 or not text.isdigit() or text == "00000000":
        return ""
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


def entries_of(rows: Iterable[dict[str, str]]) -> list[ExclusionEntry]:
    """The list's entries with the values kept (no birth date, no street address)."""
    found: list[ExclusionEntry] = []
    for row in rows:
        clean = {str(k).strip().upper(): str(v or "").strip() for k, v in row.items()}
        last, first = clean.get("LASTNAME", ""), clean.get("FIRSTNAME", "")
        business = clean.get("BUSNAME", "")
        if not (last or business):
            continue
        found.append(
            ExclusionEntry(
                last_name=last.title(),
                first_name=first.title(),
                organization=business,
                npi=_npi(clean.get("NPI", "")),
                specialty=clean.get("SPECIALTY", "").title(),
                state=clean.get("STATE", "").upper()[:2],
                exclusion_type=clean.get("EXCLTYPE", ""),
                excluded_on=_date(clean.get("EXCLDATE", "")),
                reinstated_on=_date(clean.get("REINDATE", "")),
            )
        )
    return found


class ListIndex:
    def __init__(self, entries: list[ExclusionEntry]) -> None:
        self.by_npi: dict[str, list[ExclusionEntry]] = {}
        self.by_name: dict[str, list[ExclusionEntry]] = {}
        for entry in entries:
            if entry.npi:
                self.by_npi.setdefault(entry.npi, []).append(entry)
                continue
            if entry.last_name:
                self.by_name.setdefault(_key(entry.first_name, entry.last_name), []).append(entry)
            if entry.organization:
                self.by_name.setdefault(_key(entry.organization), []).append(entry)
        self.size = len(entries)


def search(index: ListIndex, query: ExclusionQuery) -> tuple[ExclusionEntry, ...]:
    """The entries that may be the one asked about, NPI matches first."""
    found: list[ExclusionEntry] = []
    npi = _npi(query.npi)
    if npi:
        found += [replace(item, matched_by="npi") for item in index.by_npi.get(npi, [])]
    names = []
    if query.last_name.strip():
        names.append(_key(query.first_name, query.last_name))
    if query.organization.strip():
        names.append(_key(query.organization))
    for name in names:
        found += [replace(item, matched_by="name") for item in index.by_name.get(name, [])]
    return tuple(found)


class OigLeieFile:
    """`ExclusionList` from the OIG's LEIE download."""

    def __init__(
        self,
        location: str,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._location = location.strip()
        self._transport = transport
        self._clock = clock
        self._lock = threading.Lock()
        self._index: ListIndex | None = None
        self._loaded_at = 0.0
        self._list_date = ""

    @property
    def source(self) -> str:
        return SOURCE

    def _text(self) -> str:
        if not self._location:
            raise NotConnected("No OIG exclusion list is set.")
        if self._location.startswith(("https://", "http://")):
            try:
                with httpx.Client(timeout=TIMEOUT_SECONDS, transport=self._transport) as client:
                    response = client.get(self._location, follow_redirects=True)
            except httpx.HTTPError as error:
                raise OutsideSystemError("The OIG exclusion list could not be fetched.") from error
            if response.status_code != 200:
                raise OutsideSystemError(f"The OIG exclusion list answered {response.status_code}.")
            if len(response.content) > MAX_BYTES:
                raise OutsideSystemError("The OIG exclusion list is larger than expected.")
            return response.content.decode("utf-8-sig", errors="replace")
        path = Path(self._location)
        if not path.is_file():
            raise NotConnected("The OIG exclusion list is not where the setting says.")
        return path.read_text(encoding="utf-8-sig", errors="replace")

    def _loaded(self) -> tuple[ListIndex, str]:
        with self._lock:
            fresh = self._clock() - self._loaded_at < REFRESH_HOURS * 3600
            if self._index is not None and fresh:
                return self._index, self._list_date
            entries = entries_of(csv.DictReader(io.StringIO(self._text())))
            if not entries:
                raise OutsideSystemError("The OIG exclusion list has no entries.")
            self._index = ListIndex(entries)
            self._loaded_at = self._clock()
            self._list_date = datetime.now(UTC).date().isoformat()
            _log.info("oig_leie.loaded", entries=self._index.size)
            return self._index, self._list_date

    def screen(self, query: ExclusionQuery) -> ExclusionAnswer:
        index, list_date = self._loaded()
        return ExclusionAnswer(SOURCE, search(index, query), list_date)


def build_oig_leie(location: str) -> OigLeieFile | None:
    """The adapter, or None when the setting is empty or "off": screening then says it is
    not set up."""
    location = location.strip()
    if location.lower() in SWITCHED_OFF:
        return None
    return OigLeieFile(location)
