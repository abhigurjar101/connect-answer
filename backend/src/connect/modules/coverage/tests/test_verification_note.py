"""The insurance verification note: written by code from a check in a fixed template, every
unknown said as "Not given by the payer", the member ID masked, no name, birth date or
diagnosis; saved to the order (or Intake case) the check was for, with a person's edit
marked and the check's history told. Every member, name and number is invented."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID, uuid4

import pytest

from connect.integrations.ports import CoverageReply, FieldProblem
from connect.modules.coverage.application.check_ports import SavedNote
from connect.modules.coverage.application.checks import EligibilityChecks
from connect.modules.coverage.application.verification import AI_CHECKER
from connect.modules.coverage.domain.verification_note import (
    MAX_TEXT,
    NOT_GIVEN,
    NOTE_KIND,
    check_marker,
    edited_by,
    is_edited,
    masked_member_id,
)
from connect.modules.coverage.tests.check_fakes import entry
from connect.modules.coverage.tests.test_eligibility_checks import (
    MEMBER,
    ORDER,
    TENANT,
    USER,
    World,
    answer,
    ask,
)
from connect.platform.common.errors import ConflictError, ValidationError

CASE = UUID("99999999-9999-4999-8999-999999999991")


@dataclass
class _Kept:
    record_type: str
    record_id: UUID
    kind: str
    note: SavedNote


@dataclass
class MemoryOrderNotes:
    kept: list[_Kept] = field(default_factory=list[_Kept])
    now: datetime = datetime(2026, 11, 27, 15, 5)

    async def save(
        self, tenant_id: UUID, *, record_type: str, record_id: UUID, text: str, by: UUID | None
    ) -> SavedNote:
        note = SavedNote(note_id=uuid4(), at=self.now, by=by, text=text)
        self.kept.append(_Kept(record_type, record_id, NOTE_KIND, note))
        return note

    async def saved(
        self, tenant_id: UUID, *, record_type: str, record_id: UUID, marker: str
    ) -> SavedNote | None:
        for kept in reversed(self.kept):
            if (kept.record_type, kept.record_id) == (record_type, record_id) and (
                marker in kept.note.text
            ):
                return kept.note
        return None


class MemoryNames:
    async def name(self, tenant_id: UUID, user_id: UUID) -> str:
        return "Pat Example" if user_id == USER else ""


def noted(world: World) -> tuple[EligibilityChecks, MemoryOrderNotes]:
    notes = MemoryOrderNotes()
    checks = EligibilityChecks(
        world.store,
        world.payers,
        world.policies,
        world.results,
        source=world.source,
        queue=world.queue,
        shares=world.shares,
        people=world.people,
        provider=world.provider,
        lines=world.lines,
        estimator=world.estimator,
        notes=notes,
        names=MemoryNames(),
        now=lambda: world.now,
    )
    return checks, notes


def _no_blanks(text: str) -> None:
    for line in text.splitlines():
        assert not line.rstrip().endswith(":"), f"blank value: {line!r}"


def _no_identity(text: str) -> None:
    assert MEMBER not in text and "Testa" not in text and "Sampleton" not in text
    assert "1970" not in text


# ---- writing the note -------------------------------------------------------------------


async def test_a_complete_answer_gives_every_part_of_the_note() -> None:
    world = World(answer())
    checks, _notes = noted(world)
    check = (await checks.check_now(TENANT, USER, ask())).check
    text = (await checks.verification_note(TENANT, check.id)).text
    lines = text.splitlines()
    assert lines[0] == "INSURANCE VERIFICATION"
    assert "Checked: 11/27/2026 at 15:00 UTC" in lines
    assert "Payer reference: SYN-REF-1" in lines
    assert "Checked by: Pat Example" in lines
    assert check_marker(check.id) in lines
    assert "Result: Coverage active" in lines
    assert "Payer: Synthetic Health Plan" in lines
    assert "Plan name: Fixture Gold PPO" in lines
    assert "Group number: GRP-SYN" in lines
    assert "Member ID: ending in 1234" in lines
    assert "Subscriber relationship: Self" in lines
    assert "Coverage active: Yes" in lines
    assert "Term date: No end date (open-ended)" in lines
    assert "In network: Yes" in lines
    assert "Individual, in network: total $1,500.00; met $1,100.00; remaining $400.00" in lines
    assert f"Family, in network: {NOT_GIVEN}" in lines
    assert f"Individual, out of network: {NOT_GIVEN}" in lines
    assert "Individual, in network: total $5,000.00; met $2,000.00; remaining $3,000.00" in lines
    assert "Equipment purchase (12), in network: coinsurance 20%" in lines
    assert "Equipment purchase (12), in network: copay $0.00" in lines
    assert "None found" in lines
    _no_blanks(text)
    _no_identity(text)
    assert len(text) <= MAX_TEXT


async def test_an_orders_lines_are_in_the_note() -> None:
    from connect.modules.coverage.domain.verdict import OrderLine

    world = World(answer(service_types=("DM", "30")))
    world.lines.orders[ORDER] = [OrderLine("i1", "E0601", "purchase", allowed_cents=100000)]
    checks, _notes = noted(world)
    check = (await checks.check_now(TENANT, USER, ask(order_id=ORDER, service_types=()))).check
    text = (await checks.verification_note(TENANT, check.id)).text
    (line,) = [ln for ln in text.splitlines() if ln.startswith("E0601 ")]
    assert line.startswith("E0601 (purchase, quantity 1): covered ")
    assert "authorization needed " in line and "patient estimate " in line
    _no_blanks(text)


async def test_an_inactive_plan_says_so() -> None:
    world = World(answer(status="inactive"))
    checks, _notes = noted(world)
    check = (await checks.check_now(TENANT, USER, ask())).check
    lines = (await checks.verification_note(TENANT, check.id)).text.splitlines()
    assert "Result: Coverage not active" in lines
    assert "Coverage active: No" in lines


async def test_a_member_the_payer_did_not_find_is_said_and_nothing_is_guessed() -> None:
    rejected = CoverageReply(
        "rejected",
        status_code="6",
        problems=(FieldProblem("member_id", "75"),),
        rejected_by="payer",
        calls=1,
    )
    world = World(rejected)
    checks, _notes = noted(world)
    check = (await checks.check_now(TENANT, USER, ask())).check
    view = await checks.verification_note(TENANT, check.id)
    lines = view.text.splitlines()
    assert "Result: Member not found: the payer rejected the request" in lines
    assert f"Coverage active: {NOT_GIVEN}" in lines
    assert f"Plan name: {NOT_GIVEN}" in lines
    assert f"Individual, in network: {NOT_GIVEN}" in lines
    assert f"Equipment: {NOT_GIVEN}" in lines
    _no_blanks(view.text)


async def test_a_payer_that_did_not_answer_is_said() -> None:
    world = World(CoverageReply("communication_error", status_code="14", calls=1))
    checks, _notes = noted(world)
    check = (await checks.check_now(TENANT, USER, ask())).check
    assert check.state == "payer_error"
    view = await checks.verification_note(TENANT, check.id)
    lines = view.text.splitlines()
    assert "Result: The payer did not answer" in lines
    assert any(line.startswith("Why: The payer could not be reached") for line in lines)
    assert f"In network: {NOT_GIVEN}" in lines
    assert f"Payer reference: {NOT_GIVEN}" in lines
    _no_blanks(view.text)
    # It is not an order's check, so there is nowhere to save it.
    assert not view.can_save and "not for an order" in view.why_not


async def test_unknown_amounts_are_said_explicitly() -> None:
    at = "plans[0].benefits[0]"
    only_status = (entry("status", "in", f"{at}.statusDetails.inNetwork[0]", status_code="1"),)
    world = World(answer(entries=only_status))
    checks, _notes = noted(world)
    check = (await checks.check_now(TENANT, USER, ask())).check
    text = (await checks.verification_note(TENANT, check.id)).text
    lines = text.splitlines()
    deductible = lines[lines.index("DEDUCTIBLE") + 1 : lines.index("OUT OF POCKET") - 1]
    assert deductible and all(line.endswith(NOT_GIVEN) for line in deductible)
    assert f"Equipment purchase (12): {NOT_GIVEN}" in lines
    _no_blanks(text)


def test_the_member_id_is_masked_the_same_way_everywhere() -> None:
    assert masked_member_id("ZZT 0001234") == "ending in 1234"
    assert masked_member_id("123") == "on file"
    assert masked_member_id("") == ""


# ---- saving it ------------------------------------------------------------------------------


async def test_saving_keeps_the_note_on_the_order_and_tells_the_history() -> None:
    world = World(answer())
    checks, notes = noted(world)
    check = (await checks.check_now(TENANT, USER, ask(order_id=ORDER))).check
    before = await checks.verification_note(TENANT, check.id)
    assert before.can_save and before.saved is None
    assert before.target is not None and before.target.record_type == "order"
    view = await checks.save_verification_note(TENANT, USER, check.id)
    (kept,) = notes.kept
    assert (kept.record_type, kept.record_id, kept.kind) == ("order", ORDER, NOTE_KIND)
    assert kept.note.text == before.text and kept.note.by == USER
    assert view.saved is not None and not view.edited and view.saved_by == "Pat Example"
    again = await checks.verification_note(TENANT, check.id)
    assert again.saved is not None and again.saved.note_id == kept.note.note_id
    moves = await checks.history(TENANT, check.id)
    assert moves[-1].why == "verification note saved to the order" and moves[-1].by == USER
    # The history line names no patient detail.
    assert MEMBER[-4:] not in moves[-1].why


async def test_a_persons_edit_is_kept_and_marked() -> None:
    world = World(answer())
    checks, notes = noted(world)
    check = (await checks.check_now(TENANT, USER, ask(order_id=ORDER))).check
    generated = (await checks.verification_note(TENANT, check.id)).text
    # The person rewrote it and dropped the line naming the check.
    words = "Benefits confirmed with the payer. Deductible met.\r\nCall back if the plan changes."
    view = await checks.save_verification_note(TENANT, USER, check.id, words)
    saved = notes.kept[0].note.text
    assert saved.startswith("Benefits confirmed with the payer. Deductible met.\n")
    assert check_marker(check.id) in saved
    assert saved.splitlines()[-1].startswith("Edited by Pat Example on 11/27/2026")
    assert is_edited(saved) and edited_by(saved) == "Pat Example"
    assert view.edited and view.edited_by == "Pat Example"
    # Reset: the generated words saved as they are are not an edit.
    plain = await checks.save_verification_note(TENANT, USER, check.id, generated)
    assert not plain.edited and notes.kept[-1].note.text == generated
    moves = await checks.history(TENANT, check.id)
    assert "wording changed by a person" in moves[-2].why


async def test_a_note_that_cannot_be_saved_is_refused() -> None:
    world = World(answer(), answer())
    checks, notes = noted(world)
    loose = (await checks.check_now(TENANT, USER, ask())).check
    with pytest.raises(ConflictError, match="not for an order"):
        await checks.save_verification_note(TENANT, USER, loose.id)
    check = (await checks.check_now(TENANT, USER, ask(order_id=ORDER), force=True)).check
    with pytest.raises(ValidationError, match="write the note"):
        await checks.save_verification_note(TENANT, USER, check.id, "   ")
    with pytest.raises(ValidationError, match="at most"):
        await checks.save_verification_note(TENANT, USER, check.id, "x" * (MAX_TEXT + 1))
    assert notes.kept == []


async def test_an_intake_check_is_saved_on_its_case_and_checked_by_the_ai_employee() -> None:
    world = World(answer())
    checks, notes = noted(world)
    check = (
        await checks.check_now(
            TENANT, None, ask(asked_for_type="intake_case", asked_for_id=CASE), reason="intake"
        )
    ).check
    view = await checks.verification_note(TENANT, check.id)
    assert f"Checked by: {AI_CHECKER}" in view.text.splitlines()
    assert view.target is not None and view.target.record_type == "intake_case"
    await checks.save_verification_note(TENANT, USER, check.id)
    assert (notes.kept[0].record_type, notes.kept[0].record_id) == ("intake_case", CASE)
