"""Wave 3: restoring an earlier workflow version as a draft, and a one-step roll back that
drafts the version approved before the one in force, for a person to approve. Nothing
applies until then. All names are invented."""

from __future__ import annotations

from dataclasses import replace

import pytest

from connect.modules.workflows.domain.workflows import Actor
from connect.modules.workflows.tests.test_workflows import MOVES, STAGES, TENANT, Rig
from connect.platform.common.errors import ConflictError, PermissionDeniedError


async def test_roll_back_drafts_the_previous_version_and_changes_nothing_until_approved() -> None:
    rig = Rig()
    first = await rig.service.current(TENANT, "ticket")
    with pytest.raises(ConflictError, match="no earlier approved version"):
        await rig.service.rollback(TENANT, rig.person, "ticket")
    renamed = tuple(replace(s, label="Open") if s.key == "new" else s for s in STAGES)
    second = await rig.service.draft(TENANT, rig.person, "ticket", stages=renamed, moves=MOVES)
    await rig.service.approve(TENANT, rig.person, second.id)

    back = await rig.service.rollback(TENANT, rig.person, "ticket", note="the label confused")
    assert (back.state, back.version) == ("draft", 3)
    assert back.stages == first.stages
    assert back.note.startswith(f"restored from version {first.version}")
    current = await rig.service.current(TENANT, "ticket")
    assert current.id == second.id

    restored = await rig.service.restore(TENANT, rig.person, second.id)
    assert restored.state == "draft" and restored.stages == second.stages
    with pytest.raises(PermissionDeniedError):
        await rig.service.rollback(TENANT, Actor.ai_employee("helper"), "ticket")
