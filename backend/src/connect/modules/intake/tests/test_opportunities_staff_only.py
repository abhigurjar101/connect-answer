"""Sales opportunities are suggestions to staff only (feature audit 2026-12-07, wave 3
verification, C0114). Invented ids and a few plain diagnosis codes."""

from __future__ import annotations

import ast
from pathlib import Path
from uuid import uuid4

from connect.modules.intake.domain import opportunities
from connect.modules.intake.domain.opportunities import FAMILIES, PatientFacts, find


def _patient(diagnoses: tuple[str, ...], ordered: frozenset[str] = frozenset()) -> PatientFacts:
    return PatientFacts(
        patient_id=uuid4(),
        name="Testa Sampleton",
        diagnoses=diagnoses,
        ordered=ordered,
        case_id=None,
    )


def test_a_documented_diagnosis_suggests_the_family_no_order_has() -> None:
    patient = _patient(("E11.9",))
    found = find([patient])
    assert {item.family for item in found} >= {"glucose_monitors"}
    shown = next(item for item in found if item.family == "glucose_monitors")
    assert shown.diagnosis == "E11.9"
    assert "A person checks the policy's other conditions" in shown.reason


def test_nothing_is_suggested_without_a_documented_diagnosis_or_after_an_order() -> None:
    assert find([_patient(())]) == ()
    glucose = next(f for f in FAMILIES if f.key == "glucose_monitors")
    sold = _patient(("E11.9",), ordered=frozenset(glucose.codes))
    assert "glucose_monitors" not in {item.family for item in find([sold])}


def test_a_dismissed_or_switched_off_family_is_not_suggested_again() -> None:
    patient = _patient(("E11.9",))
    (first, *_rest) = find([patient])
    assert first.key not in {i.key for i in find([patient], decided=[first.key])}
    assert first.family not in {i.family for i in find([patient], off=[first.family])}


def test_the_module_can_only_suggest_it_imports_nothing_that_sends() -> None:
    tree = ast.parse(Path(opportunities.__file__).read_text(encoding="utf-8"))
    imported = {
        node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    } | {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert not [name for name in imported if "messaging" in name or "outreach" in name]
    assert "never sent to a patient" in (opportunities.__doc__ or "")
