"""Rule sets in memory: drafts and versions, approval by a person only, an AI employee that
only proposes, one current version per scope on any day, retiring, the history, and the
lookup that picks the most specific scope. All names and codes are invented."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest

from connect.modules.rules.application.service import RuleService
from connect.modules.rules.domain.rules import Actor
from connect.modules.rules.tests.fakes import PAYER_ONLY, SAMPLE, MemoryRuleStore
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 11, 26, 9, tzinfo=UTC)
TODAY = NOW.date()
PERSON = Actor.person(USER)
EMPLOYEE = Actor.ai_employee("intake")


class Rig:
    def __init__(self) -> None:
        self.store = MemoryRuleStore()
        self.clock = NOW
        self.service = RuleService(self.store, (SAMPLE, PAYER_ONLY), now=lambda: self.clock)

    async def approved(self, scope: dict[str, str], limit: int, on: date | None = None) -> UUID:
        made = await self.service.draft(TENANT, PERSON, "sample", "limits", scope, {"limit": limit})
        done = await self.service.approve(TENANT, PERSON, made.id, effective_from=on)
        return done.id


async def test_a_draft_is_versioned_changed_approved_and_kept_with_its_history() -> None:
    rig = Rig()
    first = await rig.service.draft(
        TENANT, PERSON, "sample", "limits", {"item_code": "e0601"}, {"limit": 3}, name=" CPAP "
    )
    assert (first.version, first.state, first.origin, first.name) == (1, "draft", "person", "CPAP")
    assert first.scope == {"item_code": "E0601"}
    assert await rig.service.resolve(TENANT, "sample", "limits", {"item_code": "E0601"}) is None
    changed = await rig.service.change(TENANT, PERSON, first.id, {"limit": 4, "tags": ["a"]})
    assert changed.body == {"limit": 4, "tags": ["a"]}
    approved = await rig.service.approve(TENANT, PERSON, first.id)
    assert (approved.state, approved.effective_from, approved.approved_by) == (
        "approved",
        TODAY,
        USER,
    )
    with pytest.raises(ConflictError):
        await rig.service.change(TENANT, PERSON, first.id, {"limit": 5})
    with pytest.raises(ConflictError):
        await rig.service.approve(TENANT, PERSON, first.id)
    second = await rig.service.draft(
        TENANT, PERSON, "sample", "limits", {"item_code": "E0601"}, {"limit": 9}
    )
    assert second.version == 2
    found = await rig.service.resolve(TENANT, "sample", "limits", {"item_code": "E0601"})
    assert found is not None and found.id == first.id
    await rig.service.approve(TENANT, PERSON, second.id)
    found = await rig.service.resolve(TENANT, "sample", "limits", {"item_code": "E0601"})
    assert found is not None and found.id == second.id
    old = await rig.service.existing(TENANT, first.id)
    assert old.state == "retired" and old.retire_reason == "replaced by version 2"
    versions = await rig.service.versions(TENANT, second.id)
    assert [(v.version, v.state) for v in versions] == [(1, "retired"), (2, "approved")]
    actions = [line.action for line in await rig.service.history(TENANT, first.id)]
    assert actions == ["created", "changed", "approved", "superseded"]
    with pytest.raises(NotFoundError):
        await rig.service.existing(OTHER, first.id)


async def test_an_ai_employee_only_proposes_and_a_person_decides() -> None:
    rig = Rig()
    proposed = await rig.service.draft(
        TENANT, EMPLOYEE, "sample", "limits", {"item_code": "A7030"}, {"limit": 2}
    )
    assert (proposed.origin, proposed.proposed_by, proposed.created_by) == (
        "employee",
        "intake",
        None,
    )
    for refused in (
        rig.service.approve(TENANT, EMPLOYEE, proposed.id),
        rig.service.change(TENANT, EMPLOYEE, proposed.id, {"limit": 1}),
        rig.service.retire(TENANT, EMPLOYEE, proposed.id, reason="no"),
        rig.service.approve_now(TENANT, EMPLOYEE, "sample", "limits", {}, {"limit": 1}),
    ):
        with pytest.raises(PermissionDeniedError):
            await refused
    with pytest.raises(ValidationError):
        await rig.service.draft(TENANT, Actor(), "sample", "limits", {}, {"limit": 1})
    approved = await rig.service.approve(TENANT, PERSON, proposed.id)
    assert approved.approved_by == USER and approved.origin == "employee"
    lines = await rig.service.history(TENANT, proposed.id)
    assert [(line.action, line.by_employee, line.by_user) for line in lines] == [
        ("proposed", "intake", None),
        ("approved", "", USER),
    ]


async def test_one_version_is_current_on_any_day_and_none_applies_from_a_day_past() -> None:
    rig = Rig()
    scope = {"item_code": "E0601"}
    now_id = await rig.approved(scope, 1)
    later = TODAY + timedelta(days=10)
    later_id = await rig.approved(scope, 2, on=later)
    assert (await rig.service.existing(TENANT, now_id)).state == "approved"
    on_today = await rig.service.resolve(TENANT, "sample", "limits", scope)
    on_later = await rig.service.resolve(TENANT, "sample", "limits", scope, later)
    assert on_today is not None and on_today.id == now_id
    assert on_later is not None and on_later.id == later_id
    # A version approved from today replaces every version that applies from today on.
    third = await rig.approved(scope, 3)
    assert (await rig.service.existing(TENANT, later_id)).state == "retired"
    assert (await rig.service.existing(TENANT, now_id)).state == "retired"
    found = await rig.service.resolve(TENANT, "sample", "limits", scope, later)
    assert found is not None and found.id == third
    draft = await rig.service.draft(TENANT, PERSON, "sample", "limits", scope, {"limit": 4})
    with pytest.raises(ValidationError):
        await rig.service.approve(
            TENANT, PERSON, draft.id, effective_from=TODAY - timedelta(days=1)
        )
    current = await rig.service.current(TENANT, "sample", "limits")
    assert [s.id for s in current] == [third]


async def test_a_retired_version_is_kept_and_never_used_again() -> None:
    rig = Rig()
    scope = {"payer_id": "P1"}
    kept = await rig.approved(scope, 5)
    with pytest.raises(ValidationError):
        await rig.service.retire(TENANT, PERSON, kept)
    retired = await rig.service.retire(TENANT, PERSON, kept, reason="the payer changed its rules")
    assert retired.state == "retired" and retired.retired_by == USER
    assert await rig.service.resolve(TENANT, "sample", "limits", scope) is None
    with pytest.raises(ConflictError):
        await rig.service.retire(TENANT, PERSON, kept, reason="again")
    draft = await rig.service.draft(TENANT, PERSON, "sample", "limits", scope, {"limit": 1})
    assert draft.version == 2
    discarded = await rig.service.retire(TENANT, PERSON, draft.id)
    assert discarded.state == "retired"
    with pytest.raises(ConflictError):
        await rig.service.approve(TENANT, PERSON, draft.id)
    listed = await rig.service.listed(TENANT, "sample", "limits")
    assert {s.id for s in listed} == {kept, draft.id}


async def test_the_most_specific_scope_wins_more_keys_first_then_the_kind_s_order() -> None:
    rig = Rig()
    everyone = await rig.approved({}, 1)
    by_payer = await rig.approved({"payer_id": "P1"}, 2)
    by_item = await rig.approved({"item_code": "E0601"}, 3)
    both = await rig.approved({"item_code": "E0601", "payer_id": "P1"}, 4)
    by_region = await rig.approved({"region": "NE"}, 5)

    async def pick(**lookup: str) -> UUID | None:
        found = await rig.service.resolve(TENANT, "sample", "limits", lookup)
        return found.id if found is not None else None

    assert await pick(item_code="E0601", payer_id="P1", region="NE") == both
    # Item and payer each name one key: the item code is listed first by the kind.
    assert await pick(item_code="E0601", payer_id="P2", region="NE") == by_item
    assert await pick(item_code="A7030", payer_id="P1", region="NE") == by_payer
    assert await pick(item_code="A7030", payer_id="P2", region="NE") == by_region
    assert await pick(item_code="A7030") == everyone
    # A key the kind does not know is left out of the lookup.
    assert await pick(item_code="e0601", colour="red") == by_item
    assert await rig.service.resolve(OTHER, "sample", "limits", {"payer_id": "P1"}) is None


async def test_the_scope_and_the_body_are_checked() -> None:
    rig = Rig()
    for scope, body in (
        ({"colour": "red"}, {"limit": 1}),
        ({"item_code": "E|0601"}, {"limit": 1}),
        ({"item_code": "x" * 81}, {"limit": 1}),
        ({}, {"limit": "many"}),
    ):
        with pytest.raises(ValidationError):
            await rig.service.draft(TENANT, PERSON, "sample", "limits", scope, body)
    with pytest.raises(ValidationError):
        await rig.service.draft(TENANT, PERSON, "sample", "payer_limits", {}, {"limit": 1})
    with pytest.raises(NotFoundError):
        await rig.service.draft(TENANT, PERSON, "sample", "nothing", {}, {"limit": 1})
    with pytest.raises(ValueError):
        RuleService(rig.store, (SAMPLE, SAMPLE))
    page, total = await rig.service.page(TENANT, owner="sample")
    assert (page, total) == ([], 0)


async def test_saving_at_once_is_a_draft_approved_by_the_same_person() -> None:
    rig = Rig()
    saved = await rig.service.approve_now(
        TENANT, PERSON, "sample", "limits", {"item_code": "E0601"}, {"limit": 7}
    )
    assert (saved.state, saved.version, saved.approved_by) == ("approved", 1, USER)
    again = await rig.service.approve_now(
        TENANT, PERSON, "sample", "limits", {"item_code": "E0601"}, {"limit": 8}
    )
    assert again.version == 2
    page, total = await rig.service.page(TENANT, state="approved", scope={"item_code": "E0601"})
    assert total == 1 and page[0].id == again.id
    assert rig.store.locks  # each version is numbered with its scope held
