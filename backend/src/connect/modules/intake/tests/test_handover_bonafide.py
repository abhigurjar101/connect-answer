"""The hand-over step end to end with `BonafideBrowser`, against the local fake Bonafide.

The engine's own gates, idempotency and read-back compare are unchanged; only the order
system behind the port is the browser connector instead of the simulator. Skipped when the
installed Chrome cannot start here. Synthetic data only; no real site is opened.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace

import pytest

from connect.integrations.dme.bonafide import BonafideBrowser
from connect.integrations.dme.fake_bonafide import FakeBonafide, chrome_can_start
from connect.integrations.dme.logins import PortalLogin, SecretStoreLogins
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.tests.fakes import TENANT, USER, World
from connect.platform.secrets.store import MemorySecretStore

pytestmark = pytest.mark.skipif(
    not chrome_can_start(), reason="the installed Chrome cannot start here"
)

PASSWORD = "test-password-2"


@pytest.fixture
def fake() -> Iterator[FakeBonafide]:
    with FakeBonafide() as site:
        site.users["worker"] = (PASSWORD, "")  # This client's Bonafide asks for no code.
        yield site


def _world(site: FakeBonafide) -> World:
    logins = SecretStoreLogins(MemorySecretStore(), "bonafide")
    logins.put(TENANT, PortalLogin("worker", PASSWORD))
    browser = BonafideBrowser(
        base_url=site.url, logins=logins, step_timeout_s=5.0, total_timeout_s=60.0, look_s=0.5
    )
    return World(dme_system=browser)


async def _to_handover(world: World) -> Case:
    """A clean order up to the hand-over, as the simulator tests take it."""
    case = await world.one()
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    item = world.open_item(case)
    case = await world.engine.resolve(TENANT, item.id, Resolution("registered", {}, ""), by=USER)
    return await world.engine.event(TENANT, case.id, "setup_done")


async def test_the_handover_enters_the_order_in_bonafide_and_reads_it_back(
    fake: FakeBonafide,
) -> None:
    world = _world(fake)
    case = await _to_handover(world)
    assert (case.stage, case.state) == ("done", "done")

    assert len(fake.orders) == 1
    (saved,) = fake.orders.values()
    order = world.store.orders[case.order_id]  # pyright: ignore[reportArgumentType]
    assert (order.external_id, order.state) == (saved.id, "done")
    assert [line.hcpcs for line in saved.lines] == ["E0601", "E0562"]
    assert saved.notes == f"{case.id}:handover:0"  # Our key, for the idempotency search.
    # The engine sends the normalised value (lower case), as it did to the simulator.
    assert fake.patients[saved.patient_id].last_name.casefold() == "sampleton"

    said = world.said(case)
    done = next(line for line in said if line.startswith("Done in your order system"))
    assert done == (
        f"Done in your order system: patient created; order {saved.id} made; no documents "
        f"attached; read back the same. Open it: {fake.url}orders/{saved.id}"
    )
    assert "sampleton" not in done.casefold()
    assert f"Order {order.number} entered and read back." in said
    # The screens are kept in the file store beside the case, not on disk or in a log.
    screens = [key for key in world.files.data if f"/cases/{case.id}/handover/" in key]
    assert screens and world.files.data[screens[0]].startswith(b"\x89PNG")

    # Run again: the engine's record and Bonafide's own reference both stop a second order.
    await world.store.save_case(replace(world.case(case), stage="handover", state="running"))
    await world.engine.advance(TENANT, case.id)
    assert len(fake.orders) == 1 and len(fake.patients) == 1


async def test_a_read_back_that_differs_stops_for_a_person(fake: FakeBonafide) -> None:
    fake.modes.add("wrong_readback")
    world = _world(fake)
    case = await _to_handover(world)
    assert (case.stage, case.state, case.reason) == ("handover", "needs_person", "system_problem")
    assert "does not match" in world.open_item(case).detail
    assert any("read back did NOT match" in line for line in world.said(case))
    order = world.store.orders[case.order_id]  # pyright: ignore[reportArgumentType]
    assert order.state != "done"


async def test_no_bonafide_login_for_the_client_is_a_task_for_a_person(
    fake: FakeBonafide,
) -> None:
    browser = BonafideBrowser(
        base_url=fake.url, logins=SecretStoreLogins(MemorySecretStore(), "bonafide")
    )
    world = World(dme_system=browser)
    case = await _to_handover(world)
    assert (case.stage, case.reason) == ("handover", "not_connected")
    assert fake.orders == {} and fake.sign_ins == 0
