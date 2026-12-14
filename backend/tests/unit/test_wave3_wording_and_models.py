"""Negative and wording clauses of the master prompt, asserted on the code that produces
them (feature audit 2026-12-07, wave 3 verification: C0389, C0405, C0502, C0552, C0651,
R0972, R1075, R1076, R1033). All values are invented."""

from __future__ import annotations

import ast
from datetime import UTC, date, datetime
from pathlib import Path
from types import ModuleType
from typing import Any, ClassVar, get_args
from uuid import uuid4

import pytest

import connect.composition.ai.wiring as hosts_ai
from connect.ai.prompts.concierge import concierge_knowledge, concierge_system_prompt
from connect.ai.prompts.voice_concierge import voice_concierge_system_prompt
from connect.modules.billing.domain import contracts, routing
from connect.modules.intake.domain import card_payments, lcd_seeds
from connect.modules.intake.domain.rules import RuleSource
from connect.modules.intake.domain.templates import BUILT_IN
from connect.modules.reference.domain import crosswalk
from connect.modules.reporting.domain.reports import (
    Column,
    Counter,
    Param,
    ReportDefinition,
    check_definition,
    choose_columns,
    counts,
    parse_params,
)
from connect.platform.common.errors import ValidationError
from connect.platform.config.settings import Settings

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def _imports(module: ModuleType) -> set[str]:
    assert module.__file__ is not None
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    names = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    return names | {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}


# ---- C0389 and C0405: a code is not coverage, a contract is not a price -----------------------


def test_the_code_crosswalk_knows_nothing_of_coverage_pricing_or_eligibility() -> None:
    foreign = [
        name
        for name in _imports(crosswalk)
        if name.startswith("connect.modules.") and not name.startswith("connect.modules.reference")
    ]
    assert foreign == []
    change = crosswalk.CodeChange(
        id=uuid4(),
        tenant_id=uuid4(),
        old_code="A4238",
        new_code="A4239",
        effective_from=date(2026, 1, 1),
        created_at=NOW,
        updated_at=NOW,
    )
    (warning,) = crosswalk.code_warnings("a4238", date(2026, 7, 1), [change])
    # The answer is a code to bill and words: never covered, never a price, never eligible.
    assert set(warning.__slots__) == {
        "kind",
        "code",
        "use_code",
        "effective_from",
        "effective_to",
        "words",
        "change_id",
    }
    assert "covered" not in warning.words and "eligible" not in warning.words
    assert "the code lookups, prices and claims are unchanged" in (crosswalk.__doc__ or "")


def test_contracts_and_routing_state_what_they_never_do() -> None:
    assert "Contracts never change what an item is priced at" in (contracts.__doc__ or "")
    assert "It never stops anything" in (contracts.__doc__ or "")
    assert "never clears a check and never bypasses a hold" in (routing.__doc__ or "")
    assert [n for n in _imports(contracts) if n.startswith("connect.modules.")] == []
    assert [n for n in _imports(routing) if n.startswith("connect.modules.")] == []


def test_a_rules_source_is_medicare_or_the_client_never_assumed_for_every_payer() -> None:
    assert set(get_args(RuleSource)) == {"medicare", "client"}


# ---- C0502: demo values are not universal thresholds ------------------------------------------


def test_every_drafted_policy_cites_its_lcd_and_never_guesses_its_version() -> None:
    assert lcd_seeds.SEEDS
    for seed in lcd_seeds.SEEDS:
        assert seed.lcd.id and seed.lcd.title
        assert seed.lcd.version is None, f"{seed.name}: a version nobody checked"
    assert "Check against the current LCD before approving" in lcd_seeds.SEED_NOTICE
    assert "never an approved one" in (lcd_seeds.__doc__ or "")


# ---- C0651: no promise of payment ------------------------------------------------------------


def test_what_a_patient_reads_never_promises_the_amount_or_the_payment() -> None:
    after_setup = card_payments.agreement_text(
        "after_setup", practice="Sample Supply", phone="555-0100", total_cents=12_500
    )
    assert "estimated share" in after_setup.text
    assert "The final amount may change" in after_setup.text
    assert "will ask me before charging a different amount" in after_setup.text
    rental = card_payments.agreement_text(
        "rental",
        practice="Sample Supply",
        phone="555-0100",
        total_cents=0,
        rental_month_cents=3_000,
    )
    assert "This is an estimate" in rental.text
    for text in (after_setup.text, rental.text):
        assert "guarantee" not in text.lower() and "promise" not in text.lower()


def test_the_paper_forms_say_an_estimate_may_change_and_nothing_promises_payment() -> None:
    paper = BUILT_IN["financial_responsibility"]
    assert "An estimate given before my claim is processed may change" in paper
    for kind, text in BUILT_IN.items():
        assert "guarantee" not in text.lower(), kind


# ---- C0552: no invented metrics ---------------------------------------------------------------


async def _none(_tenant: Any, _params: Any) -> list[dict[str, Any]]:
    return []


def _report(**changes: Any) -> ReportDefinition:
    base: dict[str, Any] = {
        "id": "orders.by_status",
        "title": "Orders by status",
        "owner": "orders",
        "permission": "orders.see",
        "run": _none,
        "params": (Param("start", "Start", "date"),),
        "columns": (Column("status", "Status", "text"), Column("n", "Orders", "integer")),
        "counter": Counter("status", "n"),
    }
    base.update(changes)
    return ReportDefinition(**base)


def test_a_report_is_a_coded_definition_a_browser_cannot_add_to() -> None:
    report = check_definition(_report())
    with pytest.raises(ValueError):
        check_definition(_report(id="made.up_by_browser"))
    with pytest.raises(ValidationError):
        parse_params(report, {"made_up": "1"})
    with pytest.raises(ValidationError):
        choose_columns(report, frozenset(), ["invented"])


def test_a_counter_counts_only_numbers_the_owner_returned() -> None:
    report = _report()
    rows = [{"status": "open", "n": 2}, {"status": "open", "n": "9"}, {"status": "done", "n": 1}]
    assert counts(report, rows) == [("open", 2), ("done", 1)]
    assert counts(report, []) == []


# ---- R0972, R1076: the model is a setting per employee ----------------------------------------


class _Recorded:
    made: ClassVar[list[str]] = []

    def __init__(self, *, api_key: str, model: str) -> None:
        _Recorded.made.append(model)


def test_each_employees_model_is_chosen_by_its_own_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(hosts_ai, "AnthropicLanguageModel", _Recorded)
    _Recorded.made.clear()
    # No env file: a developer's own Azure settings must not choose the model here.
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        env="local",
        anthropic_api_key="test-key",
        concierge_model="model-for-the-website",
        outreach_model="model-for-sam",
    )
    hosts_ai.concierge_model(settings)
    hosts_ai.outreach_model(settings)
    assert _Recorded.made == ["model-for-the-website", "model-for-sam"]
    assert Settings().concierge_model != Settings().outreach_model


def test_a_model_is_set_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONNECT_OUTREACH_MODEL", "env-model-for-sam")
    monkeypatch.setenv("CONNECT_CONCIERGE_MODEL", "env-model-for-the-website")
    settings = Settings()
    assert (settings.outreach_model, settings.concierge_model) == (
        "env-model-for-sam",
        "env-model-for-the-website",
    )


# ---- R1075, R1033: instructions and the FAQ knowledge the concierge works from ----------------


def test_the_concierge_is_told_its_rules_and_given_the_business_faq() -> None:
    prompt = concierge_system_prompt()
    for rule in (
        "Say you're an AI",
        "Only state what's in the knowledge below",
        "Don't invent customers, numbers or features",
        "Never ask for patient information",
    ):
        assert rule in prompt
    knowledge = concierge_knowledge()
    assert knowledge and f"<knowledge>\n{knowledge}\n</knowledge>" in prompt
    voice = voice_concierge_system_prompt()
    assert f"<knowledge>\n{knowledge}\n</knowledge>" in voice
    assert voice != prompt
