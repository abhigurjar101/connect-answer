"""How findings become open and resolved alerts."""

from datetime import UTC, datetime

import pytest

from connect.platform.alerts.alerts import RULES, Finding, reconcile

NOW = datetime(2026, 11, 16, 15, 0, tzinfo=UTC)


class MemoryAlerts:
    def __init__(self) -> None:
        self.open: dict[tuple[str, str], Finding] = {}
        self.resolved: list[tuple[str, str]] = []

    async def open_keys(self, rule: str) -> set[str]:
        return {key for found_rule, key in self.open if found_rule == rule}

    async def raise_(self, finding: Finding, *, now: datetime) -> None:
        self.open[(finding.rule, finding.key)] = finding

    async def resolve(self, rule: str, keys: set[str], *, now: datetime) -> None:
        for key in keys:
            del self.open[(rule, key)]
            self.resolved.append((rule, key))


def _failed(key: str, detail: str = "first") -> Finding:
    return Finding(
        rule="delivery.failed", key=key, severity="critical", title="Not delivered", detail=detail
    )


async def test_a_finding_opens_one_alert_and_seeing_it_again_does_not_open_another() -> None:
    store = MemoryAlerts()
    first = await reconcile(store, rules=RULES, findings=[_failed("a")], now=NOW)
    again = await reconcile(store, rules=RULES, findings=[_failed("a", "second")], now=NOW)
    assert (first.opened, first.resolved) == (1, 0)
    assert (again.opened, again.resolved) == (0, 0)
    assert store.open[("delivery.failed", "a")].detail == "second"


async def test_an_alert_resolves_when_its_finding_is_gone() -> None:
    store = MemoryAlerts()
    await reconcile(store, rules=RULES, findings=[_failed("a"), _failed("b")], now=NOW)
    outcome = await reconcile(store, rules=RULES, findings=[_failed("b")], now=NOW)
    assert (outcome.opened, outcome.resolved) == (0, 1)
    assert store.resolved == [("delivery.failed", "a")]
    assert list(store.open) == [("delivery.failed", "b")]


async def test_a_rule_that_was_not_checked_keeps_its_alerts() -> None:
    store = MemoryAlerts()
    await reconcile(store, rules=RULES, findings=[_failed("a")], now=NOW)
    outcome = await reconcile(store, rules=["approval.waiting"], findings=[], now=NOW)
    assert outcome.resolved == 0
    assert ("delivery.failed", "a") in store.open


async def test_a_finding_for_a_rule_that_was_not_checked_is_a_bug() -> None:
    with pytest.raises(ValueError, match="not checked"):
        await reconcile(
            MemoryAlerts(), rules=["approval.waiting"], findings=[_failed("a")], now=NOW
        )
