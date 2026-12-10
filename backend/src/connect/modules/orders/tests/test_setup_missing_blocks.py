"""The "setup missing" check blocks a real move when the organization raises it to an
error in Check Studio, and passes once the setup is done (feature audit 2026-12-07, wave 3
verification of wave 2 A). Invented data only."""

from __future__ import annotations

import pytest

from connect.modules.orders.domain.checks import SETUP_CHECK
from connect.modules.orders.tests.test_checks_wave2 import TENANT, USER, FakeSetup, Rig
from connect.platform.common.errors import ConflictError


async def test_setup_missing_raised_to_an_error_blocks_the_move_until_set_up() -> None:
    setup = FakeSetup(level="error", gaps=("Billing NPI (/app/setup)",))
    rig = Rig(setup=setup)
    order_id = await rig.order()
    choice = await rig.service.explain_checks(TENANT, order_id)
    chosen = next(c for c in choice.chosen if c.setting.key == SETUP_CHECK)
    assert chosen.setting.severity == "error"
    with pytest.raises(ConflictError, match="Billing NPI"):
        await rig.service.move(TENANT, order_id, "done", by=USER)
    setup.gaps = ()
    moved = await rig.service.move(TENANT, order_id, "done", by=USER)
    assert moved.order.status == "done"
