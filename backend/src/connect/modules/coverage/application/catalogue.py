"""Keeping the provider's payer catalogue: its payer list, and the rules of each payer a
check needed, refreshed by a scheduled job.

The catalogue is the provider's, shared by every organization; its calls take from the same
call budget as checks, so the job stops as soon as no call may be made and goes on at its
next run. A payer's rules are fetched only once a check asked for that payer, and again
after `RULES_DAYS`, so the daily budget is not spent on payers no one uses.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import structlog

from connect.integrations.ports import EligibilitySource, OutsideSystemError, OverBudget
from connect.modules.coverage.application.check_ports import PayerCatalogue
from connect.modules.coverage.domain.checks import Requirement, Requirements

log = structlog.get_logger(__name__)

RULES_DAYS = 7
LIST_HOURS = 20
RULES_PER_RUN = 25


@dataclass(frozen=True, slots=True)
class Refreshed:
    payers: int = 0
    rules: int = 0
    calls: int = 0
    stopped: str = ""
    """Why the run stopped early: `budget` or `error`. Empty when it finished."""


async def load_rules(
    source: EligibilitySource, catalogue: PayerCatalogue, payer_id: str, now: datetime
) -> int:
    """Fetch one payer's rules from the provider and keep them (kept as "none" when the
    provider has none, so the payer is not asked again until `RULES_DAYS` pass). Returns the
    calls made. Raises `OverBudget` and `OutsideSystemError` as the provider does."""
    answer = await source.payer_rules(payer_id)
    found = answer.rules
    await catalogue.save_rules(
        source.name,
        payer_id,
        Requirements(
            payer_id=payer_id,
            fields=tuple(
                Requirement(
                    name=f.name,
                    required=f.required,
                    label=f.label,
                    pattern=f.pattern,
                    max_length=f.max_length,
                    values=f.values,
                    known=f.known,
                )
                for f in found.fields
            ),
            alternatives=found.alternatives,
            service_types=found.service_types,
            from_provider=True,
        )
        if found is not None
        else None,
        now,
    )
    return answer.calls


async def refresh_catalogue(
    source: EligibilitySource,
    catalogue: PayerCatalogue,
    *,
    now: datetime,
    listed_at: datetime | None = None,
    rules_limit: int = RULES_PER_RUN,
) -> Refreshed:
    """The payer list when it is older than `LIST_HOURS`, then the rules that are due."""
    payers = rules = calls = 0
    try:
        if listed_at is None or now - listed_at > timedelta(hours=LIST_HOURS):
            listing = await source.payers()
            calls += listing.calls
            await catalogue.save_listing(source.name, listing.payers, now)
            payers = len(listing.payers)
        for payer_id in await catalogue.rules_due(
            source.name, now - timedelta(days=RULES_DAYS), rules_limit
        ):
            calls += await load_rules(source, catalogue, payer_id, now)
            rules += 1
    except OverBudget as over:
        log.info("eligibility.catalogue_waits", payers=payers, rules=rules)
        return Refreshed(payers, rules, calls + over.calls, "budget")
    except OutsideSystemError as error:
        log.warning("eligibility.catalogue_failed", error=type(error).__name__)
        return Refreshed(payers, rules, calls, "error")
    log.info("eligibility.catalogue_refreshed", payers=payers, rules=rules, calls=calls)
    return Refreshed(payers, rules, calls)
