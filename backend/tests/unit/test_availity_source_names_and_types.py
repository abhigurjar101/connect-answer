"""The Extend adapter keeps its own payer list and payer rules (source name
`availity-extend`) apart from the older adapter's (`availity`), the list's freshness is
counted per source, and a payer that refuses several service types at once can be sent only
the primary one (or one request per type on the older adapter), by a per-payer rule that is
off unless given. Fake transports and an in-memory catalogue: no network call."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import httpx

from connect.integrations.eligibility.availity_extend import EXTEND_NAME, AvailityExtendSource
from connect.integrations.eligibility.availity_source import NAME, AvailitySource
from connect.integrations.ports import (
    CoverageAsk,
    EligibilitySource,
    PayerListing,
    PayerRulesAnswer,
    SourcePayer,
)
from connect.modules.coverage.application.catalogue import LIST_HOURS, refresh_catalogue
from connect.modules.coverage.application.check_ports import PayerCatalogue
from connect.modules.coverage.domain.checks import Requirements
from connect.modules.coverage.domain.verification_note import (
    _HOW,  # pyright: ignore[reportPrivateUsage]
)

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


class Catalogue:
    """Just enough of `PayerCatalogue`, keyed by source like the platform table."""

    def __init__(self) -> None:
        self.listings: dict[str, dict[str, SourcePayer]] = {}
        self.listed: dict[str, datetime] = {}
        self.rules_saved: dict[tuple[str, str], Requirements | None] = {}

    async def listed_at(self, source: str) -> datetime | None:
        return self.listed.get(source)

    async def save_listing(self, source: str, payers: Any, at: datetime) -> None:
        self.listings.setdefault(source, {}).update({p.payer_id: p for p in payers})
        self.listed[source] = at

    async def save_rules(
        self, source: str, payer_id: str, rules: Requirements | None, at: datetime
    ) -> None:
        self.rules_saved[(source, payer_id)] = rules

    async def rules_due(self, source: str, older_than: datetime, limit: int) -> list[str]:
        return [p for p in self.listings.get(source, {}) if (source, p) not in self.rules_saved]


class Source:
    def __init__(self, name: str, payers: list[SourcePayer]) -> None:
        self.name = name
        self._payers = payers
        self.listed = 0

    async def payers(self) -> PayerListing:
        self.listed += 1
        return PayerListing(tuple(self._payers))

    async def payer_rules(self, payer_id: str) -> PayerRulesAnswer:
        return PayerRulesAnswer(None, calls=0)


async def refresh(source: Source, catalogue: Catalogue, now: datetime) -> None:
    """The scheduler's call: the list's age is read from the source's own name."""
    await refresh_catalogue(
        cast(EligibilitySource, source),
        cast(PayerCatalogue, catalogue),
        now=now,
        listed_at=await catalogue.listed_at(source.name),
    )


async def test_the_extend_adapter_has_its_own_source_name_and_classic_keeps_its_own() -> None:
    extend = AvailityExtendSource(token_url="", base_url="", client_id="", client_secret="")
    classic = AvailitySource(token_url="", coverages_url="", client_id="", client_secret="")
    assert extend.name == EXTEND_NAME == "availity-extend"
    assert classic.name == NAME == "availity"
    assert _HOW[extend.name] == _HOW[classic.name]  # the note still reads "Availity"


async def test_the_two_payer_lists_and_rules_do_not_mix() -> None:
    catalogue = Catalogue()
    classic = Source("availity", [SourcePayer("A1", "Classic Payer", True)])
    extend = Source("availity-extend", [SourcePayer("A1", "Extend Payer", False)])
    await refresh(classic, catalogue, NOW)
    await refresh(extend, catalogue, NOW)
    assert catalogue.listings["availity"]["A1"].name == "Classic Payer"
    assert catalogue.listings["availity"]["A1"].eligibility is True
    assert catalogue.listings["availity-extend"]["A1"].name == "Extend Payer"
    # Extend's "no rules" is kept under its own source and does not touch classic's rules.
    assert ("availity-extend", "A1") in catalogue.rules_saved
    classic_rules = Requirements(payer_id="A1", fields=(), from_provider=True)
    await catalogue.save_rules("availity", "A1", classic_rules, NOW)
    await refresh(extend, catalogue, NOW + timedelta(days=30))
    assert catalogue.rules_saved[("availity", "A1")] is classic_rules
    assert catalogue.rules_saved[("availity-extend", "A1")] is None


async def test_the_list_freshness_skip_is_per_source() -> None:
    catalogue = Catalogue()
    classic = Source("availity", [SourcePayer("A1", "Classic Payer", True)])
    extend = Source("availity-extend", [SourcePayer("E1", "Extend Payer", True)])
    await refresh(classic, catalogue, NOW)
    soon = NOW + timedelta(hours=1)
    # Classic's list is an hour old: classic skips, but Extend (never listed) fetches.
    await refresh(classic, catalogue, soon)
    await refresh(extend, catalogue, soon)
    assert (classic.listed, extend.listed) == (1, 1)
    later = soon + timedelta(hours=LIST_HOURS + 1)
    await refresh(classic, catalogue, later)
    await refresh(extend, catalogue, later)
    assert (classic.listed, extend.listed) == (2, 2)


# ---- service types -------------------------------------------------------------------------

FOUR = CoverageAsk(
    payer_id="BCBSF",
    fields={"member_id": "M1", "first_name": "Sam", "last_name": "Sample"},
    service_types=("30", "DM", "12", "18"),
)
COMPLETE: dict[str, Any] = {
    "id": "ID-1",
    "statusCode": "4",
    "status": "Complete",
    "plans": [{"benefits": [{"name": "30", "type": "30", "statusCode": "1"}]}],
}


def _client(seen: list[httpx.Request]) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 900})
        body = request.content.decode()
        code = next((c for c in ("30", "DM", "12", "18") if f"serviceType={c}" in body), "30")
        return httpx.Response(200, json={**COMPLETE, "id": f"ID-{code}"})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _extend(seen: list[httpx.Request], rules: dict[str, str] | None = None) -> AvailityExtendSource:
    return AvailityExtendSource(
        token_url="https://login.example.test/token",
        base_url="https://api.example.test/v1",
        client_id="c",
        client_secret="s",
        service_type_rules=rules,
        client=_client(seen),
    )


def _classic(seen: list[httpx.Request], rules: dict[str, str] | None = None) -> AvailitySource:
    return AvailitySource(
        token_url="https://availity.test/v1/token",
        coverages_url="https://availity.test/v1/coverages",
        client_id="c",
        client_secret="s",
        service_type_rules=rules,
        client=_client(seen),
    )


def _posts(seen: list[httpx.Request]) -> list[httpx.Request]:
    return [r for r in seen if r.method == "POST" and not r.url.path.endswith("/token")]


def _extend_types(seen: list[httpx.Request]) -> list[list[str]]:
    return [json.loads(r.content)["serviceTypes"] for r in _posts(seen)]


async def test_extend_sends_every_service_type_unless_a_payer_rule_says_primary() -> None:
    seen: list[httpx.Request] = []
    await _extend(seen).start(FOUR)
    assert _extend_types(seen) == [["30", "DM", "12", "18"]]
    seen = []
    await _extend(seen, {"bcbsf": "primary"}).start(FOUR)  # the payer id is matched loosely
    assert _extend_types(seen) == [["30"]]
    seen = []
    other = CoverageAsk("OTHER", FOUR.fields, FOUR.service_types)
    await _extend(seen, {"BCBSF": "primary"}).start(other)
    assert _extend_types(seen) == [["30", "DM", "12", "18"]]


async def test_classic_default_is_unchanged_and_a_payer_rule_can_pick_primary_or_each() -> None:
    seen: list[httpx.Request] = []
    await _classic(seen).start(FOUR)
    forms = [r.content.decode() for r in _posts(seen)]
    assert len(forms) == 1 and all(f"serviceType={c}" in forms[0] for c in ("30", "DM", "12", "18"))
    seen = []
    await _classic(seen, {"BCBSF": "primary"}).start(FOUR)
    forms = [r.content.decode() for r in _posts(seen)]
    assert len(forms) == 1 and "serviceType=30" in forms[0] and "serviceType=DM" not in forms[0]
    seen = []
    reply = await _classic(seen, {"BCBSF": "each"}).start(FOUR)
    assert len(_posts(seen)) == 4
    assert reply.state == "complete" and reply.reference == "ID-30|ID-DM|ID-12|ID-18"
    # Another payer is not touched by the rule.
    seen = []
    other = CoverageAsk("OTHER", FOUR.fields, FOUR.service_types)
    await _classic(seen, {"BCBSF": "each"}).start(other)
    assert len(_posts(seen)) == 1
