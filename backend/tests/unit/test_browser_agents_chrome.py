"""Browser agents in the installed Chrome, against a local fake portal on 127.0.0.1.

No real site is opened. The agents are the built-in Same or Similar templates with their
placeholder selectors (which the fake matches), pointed at the fake. Skipped when Chrome
cannot start here. Synthetic data only.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from structlog.testing import capture_logs

from connect.integrations.browser.fake_portal import FakeClaim, FakePortal
from connect.integrations.dme.fake_bonafide import chrome_can_start
from connect.integrations.dme.logins import PortalLogin
from connect.integrations.ports import NotConnected, OutsideSystemError, SameOrSimilarAnswer
from connect.modules.intake.application.browser_agents import BrowserAgentDesk
from connect.modules.intake.application.browser_sns import BrowserSameOrSimilar
from connect.modules.intake.domain.browser_agents import TEMPLATE_BY_KEY, step_json
from connect.modules.intake.infrastructure.browser_agent_runner import BrowserAgentRunner
from connect.modules.intake.tests.browser_agent_fakes import (
    MemoryAgents,
    MemoryFiles,
    MemoryLogins,
    desks_of,
)
from connect.modules.intake.tests.fakes import TENANT, USER

SECRET = "JBSWY3DPEHPK3PXP"  # A test secret, not anyone's.
PASSWORD = "test-password-1"
MBI = "1EG4TE5MK72"  # The shape of a Medicare number; made up.
NOW = datetime(2026, 11, 29, 15, 0, tzinfo=UTC)

needs_chrome = pytest.mark.skipif(
    not chrome_can_start(), reason="the installed Chrome cannot start here"
)


@pytest.fixture
def portal() -> Iterator[FakePortal]:
    with FakePortal() as site:
        site.users["worker"] = (PASSWORD, SECRET)
        site.claims[MBI] = [
            FakeClaim("E0601", "03/02/2025", "Sample Medical Supply"),
            FakeClaim("E0601", "07/14/2021", "Another Test DME"),
        ]
        yield site


def _body(site: FakePortal) -> dict[str, Any]:
    draft = TEMPLATE_BY_KEY["mycgs_same_or_similar"].draft
    return {
        "name": "myCGS Same or Similar",
        "system": "mycgs",
        "purpose": "same_or_similar",
        "allowed_hosts": ["127.0.0.1"],
        "start_url": site.url,
        "page_map": dict(draft.page_map),
        "sign_in": [step_json(s) for s in draft.sign_in],
        "steps": [step_json(s) for s in draft.steps],
        "row_steps": [step_json(s) for s in draft.row_steps],
        "inputs": list(draft.inputs),
        "placeholder": False,
    }


def _desk(password: str = PASSWORD, secret: str = SECRET) -> tuple[BrowserAgentDesk, MemoryAgents]:
    store = MemoryAgents()
    logins = MemoryLogins({(TENANT, "mycgs"): PortalLogin("worker", password, secret)})
    runner = BrowserAgentRunner(step_timeout_s=5.0, total_timeout_s=60.0, optional_timeout_s=1.0)
    return (
        BrowserAgentDesk(store, logins=logins, runner=runner, files=MemoryFiles(), now=lambda: NOW),
        store,
    )


async def _sns(desk: BrowserAgentDesk, state: str = "OH") -> SameOrSimilarAnswer:
    return await BrowserSameOrSimilar(desks_of(desk)).lookup_for(
        tenant_id=TENANT,
        case_id=None,
        medicare=True,
        state=state,
        first_name="Quill",
        last_name="Testerly",
        payer_id="MCR01",
        member_id=MBI,
        birth_date="1961-04-09",
        hcpcs=["E0601", "A7030"],
    )


async def _approve(desk: BrowserAgentDesk, site: FakePortal) -> None:
    made = await desk.create(TENANT, by=USER, body=_body(site))
    await desk.approve(TENANT, made.id, by=USER, administrator=True)
    await desk.switch(TENANT, made.agent_id, True, administrator=True)


@needs_chrome
async def test_a_studio_test_run_signs_in_with_a_code_and_shows_each_step(
    portal: FakePortal,
) -> None:
    desk, store = _desk()
    made = await desk.create(TENANT, by=USER, body=_body(portal))
    values = {
        "member.mbi": MBI,
        "member.first_name": "Quill",
        "member.last_name": "Testerly",
        "member.birth_date": "04/09/1961",
        "hcpcs": "E0601",
    }
    with capture_logs() as logs:
        done = await desk.test_run(TENANT, made.id, url=portal.url, values=values, by=USER)
    assert done.run.outcome == "done", done.run.problem
    assert len(done.outputs.rows) == 2
    assert done.outputs.rows[0]["row.supplier"] == "Sample Medical Supply"
    # A screenshot after every step that ran (sign-in with the code, task and two rows).
    assert len(done.run.screenshots) == len(done.run.steps_done) > 10
    assert portal.searches == [(MBI, "E0601", "04/09/1961")]
    for entry in logs:
        assert MBI not in str(entry) and "Testerly" not in str(entry) and PASSWORD not in str(entry)
    assert store.runs[0][0].trigger == "test"


@needs_chrome
async def test_same_or_similar_runs_the_approved_agent_and_reads_the_rows(
    portal: FakePortal,
) -> None:
    desk, store = _desk()
    await _approve(desk, portal)
    answer = await _sns(desk)
    assert answer.similar_found
    assert answer.detail == (
        "myCGS shows: E0601 on 2025-03-02 by Sample Medical Supply; "
        "E0601 on 2021-07-14 by Another Test DME"
    )
    assert [s[1] for s in portal.searches] == ["E0601", "A7030"]
    assert portal.sign_ins == 1
    run = store.runs[-1][0]
    assert (run.trigger, run.outcome) == ("case_step", "done")
    assert not run.screenshots  # Only failures and screenshot steps keep pictures.


@needs_chrome
async def test_a_wrong_password_is_not_connected(portal: FakePortal) -> None:
    desk, store = _desk(password="wrong-password")
    await _approve(desk, portal)
    with pytest.raises(NotConnected):
        await _sns(desk)
    assert store.runs[-1][0].outcome == "not_connected"


@needs_chrome
async def test_a_changed_screen_names_the_step_and_key_never_the_page(portal: FakePortal) -> None:
    portal.modes.add("renamed")
    desk, store = _desk()
    await _approve(desk, portal)
    with pytest.raises(OutsideSystemError, match="type code") as raised:
        await _sns(desk)
    assert "Sample Medical" not in str(raised.value)
    run = store.runs[-1][0]
    assert (run.outcome, run.failed_step, run.failed_key) == ("failed", "type code", "sns.hcpcs")
    assert run.screenshots  # The picture where it failed.


@needs_chrome
async def test_a_row_count_that_is_not_a_number_is_a_failure(portal: FakePortal) -> None:
    portal.modes.add("bad_count")
    desk, _store = _desk()
    await _approve(desk, portal)
    with pytest.raises(OutsideSystemError, match="number of result rows"):
        await _sns(desk)
