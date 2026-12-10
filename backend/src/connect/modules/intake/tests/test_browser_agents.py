"""Browser agents: versions and approval, the "writes data" flag, the studio's proposal,
run history, retention, the Same or Similar adapter and the process editor's blocks.

The browser is a stub here; `backend/tests/unit/test_browser_agents_chrome.py` drives the
installed Chrome against local fake pages. Synthetic data only.
"""

from __future__ import annotations

import copy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from connect.integrations.dme.logins import PortalLogin
from connect.integrations.ports import NotConnected, OutsideSystemError
from connect.modules.intake.application.browser_agents import (
    AgentResult,
    BrowserAgentDesk,
    TaskResult,
)
from connect.modules.intake.application.browser_sns import (
    BrowserSameOrSimilar,
    answer_of,
    iso_date,
    portal_date,
)
from connect.modules.intake.domain.browser_agents import (
    TEMPLATE_BY_KEY,
    TEMPLATES,
    AgentStep,
    AgentVersion,
    approval_problems,
    approve,
    check_agent,
    draft_of,
    new_agent,
    runnable,
    step_diff,
    step_json,
    switch,
    url_allowed,
)
from connect.modules.intake.domain.calls import CALL_PURPOSES
from connect.modules.intake.domain.medicare_jurisdiction import (
    JURISDICTION_OF_STATE,
    contractor_of,
    jurisdiction_of,
)
from connect.modules.intake.domain.process import (
    TEMPLATE_BY_KEY as PROCESS_TEMPLATES,
)
from connect.modules.intake.domain.process import (
    VOICE_PURPOSES,
    plain_words,
    process_body,
    process_of,
    process_warnings,
)
from connect.modules.intake.domain.process_try import PastOrder, try_process
from connect.modules.intake.infrastructure.simulators import SimulatedSameOrSimilar
from connect.modules.intake.tests.browser_agent_fakes import (
    MemoryAgents,
    MemoryFiles,
    MemoryLogins,
    StubModel,
    StubRunner,
    desks_of,
    model_steps,
)
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.platform.common.errors import ConflictError, PermissionDeniedError, ValidationError

NOW = datetime(2026, 11, 29, 15, 0, tzinfo=UTC)
OTHER_USER = UUID("00000000-0000-0000-0000-0000000000a2")
LOGIN = PortalLogin("worker", "test-password-1", "")


def _recorded(template: str = "mycgs_same_or_similar", **changes: Any) -> dict[str, Any]:
    """A template's body with its selectors marked recorded, on a local fake host."""
    draft = TEMPLATE_BY_KEY[template].draft
    body: dict[str, Any] = {
        "name": draft.name,
        "system": draft.system,
        "purpose": draft.purpose,
        "allowed_hosts": ["127.0.0.1"],
        "start_url": "http://127.0.0.1:9/",
        "page_map": dict(draft.page_map),
        "sign_in": [step_json(s) for s in draft.sign_in],
        "steps": [step_json(s) for s in draft.steps],
        "row_steps": [step_json(s) for s in draft.row_steps],
        "inputs": list(draft.inputs),
        "description": "Recorded on the fake.",
        "placeholder": False,
    }
    body.update(changes)
    return body


def _desk(
    store: MemoryAgents | None = None,
    *,
    runner: StubRunner | None = None,
    model: StubModel | None = None,
    login: bool = True,
) -> tuple[BrowserAgentDesk, MemoryAgents, MemoryFiles]:
    store = store or MemoryAgents()
    files = MemoryFiles()
    logins = MemoryLogins()
    if login:
        for portal in ("mycgs", "noridian", "parachute"):
            logins.logins[(TENANT, portal)] = LOGIN
    desk = BrowserAgentDesk(
        store,
        logins=logins,
        runner=runner or StubRunner(),
        files=files,
        model=model,
        now=lambda: NOW,
    )
    return desk, store, files


async def _approved(desk: BrowserAgentDesk, body: dict[str, Any] | None = None) -> AgentVersion:
    made = await desk.create(TENANT, by=USER, body=body or _recorded())
    done = await desk.approve(TENANT, made.id, by=USER, administrator=True)
    return await desk.switch(TENANT, done.agent_id, True, administrator=True)


# ---- versions and approval -----------------------------------------------------------


def test_the_built_in_templates_are_drafts_with_placeholder_selectors() -> None:
    assert {t.name for t in TEMPLATES} == {
        "myCGS Same or Similar",
        "Noridian Same or Similar",
        "Medicare eligibility (myCGS)",
        "Parachute fax pull",
    }
    for template in TEMPLATES:
        agent = new_agent(TENANT, template.draft, by=USER, now=NOW, template=template.key)
        check_agent(agent)
        assert agent.status == "draft" and not agent.enabled and agent.placeholder
        assert any("placeholder" in p for p in approval_problems(agent))
        with pytest.raises(ValidationError, match="placeholder"):
            approve([agent], agent.id, by=USER, administrator=True, now=NOW)


async def test_only_an_owner_or_administrator_approves_and_only_a_draft() -> None:
    desk, _store, _files = _desk()
    made = await desk.create(TENANT, by=USER, body=_recorded())
    with pytest.raises(PermissionDeniedError):
        await desk.approve(TENANT, made.id, by=USER, administrator=False)
    done = await desk.approve(TENANT, made.id, by=OTHER_USER, administrator=True)
    assert (done.status, done.approved_by, done.enabled) == ("approved", OTHER_USER, False)
    with pytest.raises(ConflictError):
        await desk.approve(TENANT, made.id, by=USER, administrator=True)


async def test_an_edit_is_a_new_draft_and_only_the_approved_version_runs() -> None:
    desk, store, _files = _desk()
    first = await _approved(desk)
    assert runnable(store.versions.values()) == first
    edited = await desk.save(TENANT, first.agent_id, _recorded(name="SNS v2"), by=USER)
    assert (edited.version, edited.status, edited.enabled) == (2, "draft", False)
    assert store.versions[first.id].status == "approved"
    assert runnable(store.versions.values()) == store.versions[first.id]
    # A second edit goes into the same open draft.
    again = await desk.save(TENANT, first.agent_id, _recorded(name="SNS v2b"), by=USER)
    assert (again.id, again.version) == (edited.id, 2)
    second = await desk.approve(TENANT, again.id, by=USER, administrator=True)
    assert store.versions[first.id].status == "retired"
    assert (second.status, second.enabled) == ("approved", True)  # the switch carries over
    found = await desk.runnable_for(TENANT, "same_or_similar", "mycgs")
    assert found is not None and found.version == 2


async def test_a_switched_off_or_retired_agent_does_not_run() -> None:
    desk, _store, _files = _desk()
    agent = await _approved(desk)
    await desk.switch(TENANT, agent.agent_id, False, administrator=True)
    assert await desk.runnable_for(TENANT, "same_or_similar", "mycgs") is None
    with pytest.raises(PermissionDeniedError):
        await desk.switch(TENANT, agent.agent_id, True, administrator=False)
    with pytest.raises(PermissionDeniedError):
        await desk.retire(TENANT, agent.id, administrator=False)
    retired = await desk.retire(TENANT, agent.id, administrator=True)
    assert (retired.status, retired.enabled) == ("retired", False)
    with pytest.raises(ConflictError):
        switch(retired, True, administrator=True, now=NOW)


def test_writes_data_is_true_when_any_step_writes() -> None:
    body = _recorded("parachute_fax_pull")
    agent = new_agent(TENANT, draft_of(body), by=USER, now=NOW)
    assert not agent.writes_data
    body["steps"].append(
        {"kind": "click", "key": "mark received", "target": "inbox.list", "writes": True}
    )
    agent = new_agent(TENANT, draft_of(body), by=USER, now=NOW)
    assert agent.writes_data


def test_a_same_or_similar_agent_may_not_write_or_take_other_inputs() -> None:
    body = _recorded()
    body["steps"][6]["writes"] = True
    body["inputs"] = [*body["inputs"], "order.notes"]
    agent = new_agent(TENANT, draft_of(body), by=USER, now=NOW)
    problems = " ".join(approval_problems(agent))
    assert "only reads" in problems and "order.notes" in problems


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"allowed_hosts": ["not a host"]}, "not a host name"),
        ({"start_url": "https://elsewhere.example/"}, "start address"),
        (
            {"start_url": "http://portal.example/", "allowed_hosts": ["portal.example"]},
            "start address",
        ),
        ({"page_map": {"sns.mbi": "#x-{member.mbi}"}}, "page map has no key"),
    ],
)
def test_the_studio_refuses_what_could_not_run_safely(change: dict[str, Any], words: str) -> None:
    with pytest.raises(ValidationError, match=words):
        new_agent(TENANT, draft_of(_recorded(**change)), by=USER, now=NOW)


def test_patient_values_never_go_into_a_selector_or_login_values_outside_sign_in() -> None:
    body = _recorded()
    body["page_map"]["sns.mbi"] = "#mbi-{member.mbi}"
    with pytest.raises(ValidationError, match="never into selectors"):
        new_agent(TENANT, draft_of(body), by=USER, now=NOW)
    body = _recorded()
    body["steps"][1]["value"] = "{login.password}"
    with pytest.raises(ValidationError, match="only to sign in"):
        new_agent(TENANT, draft_of(body), by=USER, now=NOW)


def test_only_https_on_an_allowed_host_or_http_to_this_machine() -> None:
    hosts = ("portal.example", "127.0.0.1")
    assert url_allowed("https://portal.example/x", hosts)
    assert not url_allowed("http://portal.example/x", hosts)
    assert url_allowed("http://127.0.0.1:8080/", hosts)
    assert not url_allowed("https://evil.example/", hosts)


# ---- the studio's proposal -----------------------------------------------------------


async def test_a_proposal_is_shown_as_a_difference_and_saved_only_when_accepted() -> None:
    proposal_answer = model_steps(
        {"kind": "goto", "key": "open same or similar", "value": "/sns/inquiry"},
        {
            "kind": "fill",
            "key": "type medicare number",
            "target": "sns.mbi",
            "value": "{member.mbi}",
        },
        {"kind": "fill", "key": "type code", "target": "sns.hcpcs", "value": "{hcpcs}"},
        {"kind": "click", "key": "search", "target": "sns.submit"},
        {"kind": "wait_for", "key": "wait for results", "target": "sns.results"},
        {
            "kind": "read",
            "key": "read row count",
            "target": "sns.results",
            "into": "rows.count",
            "read": "attribute",
            "attribute": "data-count",
        },
        {"kind": "click", "key": "made up", "target": "sns.not_there"},
    )
    model = StubModel(proposal_answer)
    desk, store, _files = _desk(model=model)
    made = await desk.create(TENANT, by=USER, body=_recorded())
    proposal = await desk.propose(TENANT, made.id, "steps", "Search one code and count rows")
    assert "Search one code" in model.prompts[0]
    assert [s.key for s in proposal.steps][-1] == "read row count"
    assert any("sns.not_there" in p for p in proposal.problems)
    changes = {c.key: c.change for c in proposal.changes}
    assert changes["type last name"] == "removed" and changes["search"] == "same"
    # Rejected: nothing changed.
    assert store.versions[made.id] == made
    # Accepted: the person saves the draft with the proposed steps.
    body = _recorded(steps=[step_json(s) for s in proposal.steps])
    saved = await desk.save(TENANT, made.agent_id, body, by=USER)
    assert [s.key for s in saved.steps] == [s.key for s in proposal.steps]
    assert saved.id == made.id and saved.status == "draft"


async def test_no_model_no_proposal() -> None:
    desk, _store, _files = _desk()
    made = await desk.create(TENANT, by=USER, body=_recorded())
    assert not desk.proposes
    with pytest.raises(ValidationError, match="No model"):
        await desk.propose(TENANT, made.id, "steps", "anything")


def test_step_diff_names_added_changed_and_removed_steps() -> None:
    a = AgentStep("click", "one", "x")
    b = AgentStep("click", "two", "y")
    lines = step_diff([a, b], [replace(a, target="z"), AgentStep("click", "three", "w")])
    assert [(line.change, line.key) for line in lines] == [
        ("changed", "one"),
        ("added", "three"),
        ("removed", "two"),
    ]


# ---- test runs and the run history -----------------------------------------------------


async def test_a_test_run_keeps_safe_words_screenshots_and_sealed_outputs_only() -> None:
    runner = StubRunner(
        AgentResult(
            "failed",
            "failed",
            failed_step="type code",
            failed_key="sns.hcpcs",
            problem="The myCGS (Medicare, CGS) screen has changed or is slow: step 'type code'.",
            tasks=(TaskResult(values={"secret.read": "ZZT900111"}),),
            screenshots=(("task.open (after)", b"png-1"), ("task.type code.failed", b"png-2")),
            steps_done=("sign_in: open sign-in",),
        )
    )
    desk, store, files = _desk(runner=runner)
    made = await desk.create(TENANT, by=USER, body=_recorded())
    values = {
        "member.mbi": "1EG4TE5MK72",
        "member.first_name": "Quill",
        "member.last_name": "Testerly",
        "member.birth_date": "04/09/1961",
        "hcpcs": "E0601",
    }
    done = await desk.test_run(TENANT, made.id, url="http://127.0.0.1:9/", values=values, by=USER)
    run = done.run
    assert (run.outcome, run.failed_step, run.failed_key, run.trigger) == (
        "failed",
        "type code",
        "sns.hcpcs",
        "test",
    )
    assert len(run.screenshots) == 2 and all(k in files.files for k in run.screenshots)
    # No input value is kept in the run's plain record.
    plain = repr(run) + run.problem + " ".join(run.steps_done) + run.agent_name
    for value in values.values():
        assert value not in plain
    assert "ZZT900111" not in plain
    # What it read is kept apart, for the sealed column.
    assert store.runs[0][1].values == {"secret.read": "ZZT900111"}
    assert runner.asked[0][2] == [values]
    with pytest.raises(PermissionDeniedError):
        await desk.run_outputs(TENANT, run.id, administrator=False)
    assert await desk.screenshot(TENANT, run.id, 2) == b"png-2"


async def test_a_test_run_is_only_on_an_allowed_host_and_needs_test_values() -> None:
    desk, _store, _files = _desk()
    made = await desk.create(TENANT, by=USER, body=_recorded())
    with pytest.raises(ValidationError, match="allowed hosts"):
        await desk.test_run(TENANT, made.id, url="https://www.mycgsportal.com/", values={}, by=USER)
    with pytest.raises(ValidationError, match="test value"):
        await desk.test_run(TENANT, made.id, url="http://127.0.0.1:9/", values={}, by=USER)


async def test_a_test_run_of_an_agent_that_writes_needs_a_confirmation() -> None:
    body = _recorded("parachute_fax_pull")
    body["steps"].append(
        {"kind": "click", "key": "mark received", "target": "inbox.list", "writes": True}
    )
    desk, _store, _files = _desk()
    made = await desk.create(TENANT, by=USER, body=body)
    with pytest.raises(ValidationError, match="Tick the box"):
        await desk.test_run(TENANT, made.id, url="http://127.0.0.1:9/", values={}, by=USER)
    done = await desk.test_run(
        TENANT, made.id, url="http://127.0.0.1:9/", values={}, by=USER, confirm_writes=True
    )
    assert done.run.outcome == "done"


async def test_no_login_is_a_run_that_could_not_sign_in() -> None:
    runner = StubRunner()
    desk, _store, _files = _desk(runner=runner, login=False)
    made = await desk.create(TENANT, by=USER, body=_recorded("parachute_fax_pull"))
    done = await desk.test_run(TENANT, made.id, url="http://127.0.0.1:9/", values={}, by=USER)
    assert done.run.outcome == "not_connected" and not runner.asked


async def test_runs_older_than_the_retention_are_deleted_with_their_screenshots() -> None:
    runner = StubRunner(AgentResult("done", tasks=(TaskResult(),), screenshots=(("a", b"1"),)))
    store = MemoryAgents()
    clock = [NOW - timedelta(days=100)]
    files = MemoryFiles()
    logins = MemoryLogins({(TENANT, "parachute"): LOGIN})
    desk = BrowserAgentDesk(store, logins=logins, runner=runner, files=files, now=lambda: clock[0])
    made = await desk.create(TENANT, by=USER, body=_recorded("parachute_fax_pull"))
    await desk.test_run(TENANT, made.id, url="http://127.0.0.1:9/", values={}, by=USER)
    clock[0] = NOW
    await desk.test_run(TENANT, made.id, url="http://127.0.0.1:9/", values={}, by=USER)
    with pytest.raises(PermissionDeniedError):
        await desk.save_settings(TENANT, 30, by=USER, administrator=False)
    with pytest.raises(ValidationError):
        await desk.save_settings(TENANT, 0, by=USER, administrator=True)
    await desk.save_settings(TENANT, 30, by=USER, administrator=True)
    assert await desk.prune(TENANT) == 1
    assert len(store.runs) == 1 and len(files.files) == 1


# ---- Same or Similar through the browser worker ---------------------------------------


def test_every_state_has_its_dme_mac_jurisdiction() -> None:
    states = {
        "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI", "ID", "IL",
        "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE",
        "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD",
        "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
    }  # fmt: skip
    assert states <= set(JURISDICTION_OF_STATE)
    assert (jurisdiction_of("ny"), contractor_of("NY")) == ("A", "noridian")
    assert (jurisdiction_of("OH"), contractor_of("OH")) == ("B", "mycgs")
    assert (jurisdiction_of("TX"), contractor_of("TX")) == ("C", "mycgs")
    assert (jurisdiction_of("CA"), contractor_of("CA")) == ("D", "noridian")
    assert contractor_of("PR") == "mycgs" and contractor_of("GU") == "noridian"
    assert contractor_of("") is None and contractor_of("ZZ") is None


def _sns_runner(*rows: dict[str, str], left: int = 0) -> StubRunner:
    return StubRunner(
        AgentResult("done", tasks=(TaskResult(rows=tuple(rows), rows_left_out=left),))
    )


async def _sns(
    desk: BrowserAgentDesk, *, state: str, medicare: bool = True, fallback: bool = False
) -> Any:
    adapter = BrowserSameOrSimilar(
        desks_of(desk), fallback=SimulatedSameOrSimilar() if fallback else None
    )
    return await adapter.lookup_for(
        tenant_id=TENANT,
        case_id=None,
        medicare=medicare,
        state=state,
        first_name="Quill",
        last_name="Testerly",
        payer_id="MCR01",
        member_id="1eg4te5mk72",
        birth_date="1961-04-09",
        hcpcs=["E0601", "e0601", "A7030"],
    )


async def test_the_state_picks_the_contractor_and_its_agent_runs_once_per_code() -> None:
    runner = _sns_runner(
        {"row.hcpcs": "E0601", "row.date_of_service": "03/02/2025", "row.supplier": "Sample DME"}
    )
    desk, store, _files = _desk(runner=runner)
    cgs = await _approved(desk)
    noridian = await _approved(
        desk, _recorded("noridian_same_or_similar", start_url="http://127.0.0.1:8/")
    )
    answer = await _sns(desk, state="OH")
    agent, base, tasks = runner.asked[0]
    assert agent.agent_id == cgs.agent_id and base == "http://127.0.0.1:9/"
    assert [t["hcpcs"] for t in tasks] == ["E0601", "A7030"]
    assert tasks[0]["member.mbi"] == "1EG4TE5MK72" and tasks[0]["member.birth_date"] == "04/09/1961"
    assert answer.similar_found
    assert answer.detail == "myCGS shows: E0601 on 2025-03-02 by Sample DME"
    assert store.runs[-1][0].trigger == "case_step"
    await _sns(desk, state="CA")
    assert runner.asked[1][0].agent_id == noridian.agent_id


async def test_none_found_and_rows_left_out_are_said_plainly() -> None:
    assert not answer_of(AgentResult("done", tasks=(TaskResult(),)), "myCGS").similar_found
    many = answer_of(
        AgentResult("done", tasks=(TaskResult(rows=({"row.hcpcs": "E0601"},), rows_left_out=3),)),
        "myCGS",
    )
    assert many.similar_found and "3 more rows not read" in many.detail
    assert portal_date("1961-04-09") == "04/09/1961" and iso_date("04/09/1961") == "1961-04-09"


async def test_the_runners_errors_become_the_platforms() -> None:
    desk, _store, _files = _desk(
        runner=StubRunner(
            AgentResult("failed", "not_connected", problem="The sign-in was refused.")
        )
    )
    await _approved(desk)
    with pytest.raises(NotConnected, match="refused"):
        await _sns(desk, state="OH")
    desk, _store, _files = _desk(
        runner=StubRunner(AgentResult("failed", "failed", problem="The screen has changed."))
    )
    await _approved(desk)
    with pytest.raises(OutsideSystemError, match="changed"):
        await _sns(desk, state="OH")


async def test_without_an_agent_a_login_medicare_or_a_state_it_falls_back_or_asks() -> None:
    desk, _store, _files = _desk(runner=_sns_runner())
    with pytest.raises(NotConnected, match="No approved"):
        await _sns(desk, state="OH")
    assert not (await _sns(desk, state="OH", fallback=True)).similar_found  # the simulator
    with pytest.raises(NotConnected, match="state"):
        await _sns(desk, state="")
    with pytest.raises(NotConnected, match="Medicare members only"):
        await _sns(desk, state="OH", medicare=False)
    no_login, _store, _files = _desk(runner=_sns_runner(), login=False)
    await _approved(no_login)
    with pytest.raises(NotConnected, match="No login"):
        await _sns(no_login, state="OH")


async def test_the_engine_asks_a_per_client_check_with_the_client_and_the_state() -> None:
    asked: list[dict[str, Any]] = []

    class Recording:
        def lookup(self, **_: Any) -> Any:  # pragma: no cover - not used
            raise AssertionError("the per-client check is asked")

        async def lookup_for(self, **values: Any) -> Any:
            asked.append(values)
            return SimulatedSameOrSimilar().lookup(
                payer_id=values["payer_id"],
                member_id=values["member_id"],
                birth_date=values["birth_date"],
                hcpcs=values["hcpcs"],
            )

    world = World()
    world.engine._outside = replace(world.outside, same_similar=Recording())  # pyright: ignore[reportPrivateUsage]
    case = await world.one(CPAP_FAX)
    assert asked, "Same or Similar was asked"
    assert asked[0]["tenant_id"] == TENANT and asked[0]["case_id"] == case.id
    assert asked[0]["state"] == case.value("patient_state")
    assert asked[0]["last_name"] == case.value("patient_last_name")


# ---- the process editor's blocks -------------------------------------------------------

AGENT_ID = "11111111-2222-3333-4444-555555555555"
BLOCKS = [
    {
        "key": "run_sns",
        "label": "Check myCGS",
        "kind": "browser_agent",
        "attach": "before",
        "stage": "eligibility",
        "agent_id": AGENT_ID,
        "agent_name": "myCGS Same or Similar",
        "agent_inputs": [{"name": "member.mbi", "to": "member_id"}],
        "agent_outputs": [{"name": "row.hcpcs", "to": "note"}],
    },
    {
        "key": "call_payer",
        "label": "Ask the payer",
        "kind": "voice_call",
        "attach": "after",
        "stage": "eligibility",
        "voice_purpose": "payer_benefits",
    },
    {
        "key": "pause",
        "label": "Give it a day",
        "kind": "wait",
        "attach": "before",
        "stage": "authorization",
        "wait_hours": 24,
    },
]


def _process_body(blocks: list[dict[str, Any]]) -> dict[str, Any]:
    body = copy.deepcopy(dict(PROCESS_TEMPLATES["standard"].body))
    body["custom_steps"] = blocks
    return body


def test_blocks_read_write_and_say_what_they_do() -> None:
    process = process_of(_process_body(BLOCKS))
    again = process_of(process_body(process))
    assert again == process
    words = " ".join(plain_words(process))
    assert 'the browser agent "myCGS Same or Similar" runs' in words
    assert "member_id as member.mbi" in words and "row.hcpcs into a note" in words
    assert 'the voice call "Payer: benefits" is made' in words
    assert "waits 24 hours" in words
    assert any("task for a person for now" in w for w in process_warnings(process))
    # Voice AI owns the purposes; the process editor names them, so the two stay equal.
    assert set(VOICE_PURPOSES) == set(CALL_PURPOSES)


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"agent_id": "not-an-id"}, "choose the browser agent"),
        ({"agent_inputs": [{"name": "member.mbi", "to": "made_up"}]}, "case value"),
        ({"agent_outputs": [{"name": "row.hcpcs", "to": "somewhere"}]}, "where the output"),
    ],
)
def test_a_browser_agent_block_is_checked(change: dict[str, Any], words: str) -> None:
    block = {**BLOCKS[0], **change}
    with pytest.raises(ValidationError, match=words):
        process_of(_process_body([block]))


def test_a_voice_or_wait_block_is_checked() -> None:
    with pytest.raises(ValidationError, match="the call of"):
        process_of(_process_body([{**BLOCKS[1], "voice_purpose": "sell_things"}]))
    with pytest.raises(ValidationError, match="how many hours"):
        process_of(_process_body([{**BLOCKS[2], "wait_hours": None}]))


def test_trying_a_process_says_what_a_block_would_do_without_running_it() -> None:
    process = process_of(_process_body(BLOCKS))
    order = PastOrder(
        case_id=UUID(int=1),
        number="IN-000001",
        stage="authorization",
        state="waiting",
        ran=frozenset({"qualify", "eligibility", "same_similar"}),
        marks=frozenset(),
        facts={"payer.id": "SHP01"},
    )
    result = try_process(process, [order])
    customs = result.differences[0].custom_steps
    assert "would run agent myCGS Same or Similar (custom step 'Check myCGS')" in customs
    assert "would make the voice call \"Payer: benefits\" (custom step 'Ask the payer')" in customs
    assert "would wait 24 hours (custom step 'Give it a day')" in customs


async def test_a_browser_agent_block_opens_a_task_for_a_person_and_a_wait_block_waits() -> None:
    world = World()
    world.approve_process(_process_body([BLOCKS[0]]))
    case = await world.one()
    assert (case.stage, case.reason, case.custom_step) == ("eligibility", "custom_step", "run_sns")
    assert "myCGS Same or Similar" in world.open_item(case).detail

    world = World()
    world.approve_process(_process_body([BLOCKS[2]]))
    case = await world.one()
    assert (case.state, case.waiting_for) == ("waiting", "process_wait")
    assert "process:custom:pause" in case.marks
