"""GF15: where the AI stops, the hand-over scope and the person's task after the endpoint.

Off by default: every order runs to Done exactly as before, also with an endpoint saved but
not switched on. On: later steps never run, the case shows "Stopped at: <step>; waiting on:
<task>", and the task is a "Needs you" item for its role, raised once. A process may name its
own endpoint, used only while the organization's switch is on; a process without one reads
and writes exactly as before, and nothing may follow Hand over as a custom step. The
preview writes nothing; the switch needs an owner or administrator and the preview.
Synthetic data only."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest

from connect.modules.intake.application.desk import Actor, path_of
from connect.modules.intake.application.endpoint import EVERY_ORDER, EndpointDesk
from connect.modules.intake.application.ports import (
    CasePayer,
    HandoverFile,
    HandoverPatient,
    HandoverStep,
)
from connect.modules.intake.domain.case import Resolution
from connect.modules.intake.domain.configured_checks import ConfiguredResults
from connect.modules.intake.domain.endpoint import (
    EndpointRun,
    clean_endpoint,
    endpoint_of,
    endpoint_words,
    run_from,
    run_json,
)
from connect.modules.intake.domain.process import (
    BUILT_IN,
    default_process,
    process_body,
    process_of,
    process_warnings,
)
from connect.modules.intake.domain.workflow import (
    STAGES,
    Endpoint,
    EndpointTask,
    Settings,
    Stage,
    next_stage,
)
from connect.modules.intake.infrastructure.repository import settings_from_json, settings_json
from connect.modules.intake.tests.fakes import TENANT, USER, World
from connect.platform.common.errors import PermissionDeniedError, ValidationError

RMS_OFF: frozenset[Stage] = frozenset({"same_similar", "authorization", "registration", "schedule"})
"""The stages RMS's initial flow switches off."""
SALES_ORDER = EndpointTask(
    "Create the sales order", "intake", "Create it in the order system.", due_hours=24
)
AFTER_REVIEW = Endpoint("review", "order", SALES_ORDER)
ADMIN = Actor(USER, administrator=True)
MEMBER = Actor(USER, administrator=False)


class Steps:
    """The order system's patient and document steps, answering what the test sets."""

    def __init__(self, patient: str = "done", document: str = "done") -> None:
        self.patient = patient
        self.document = document
        self.patients: dict[str, str] = {}
        self.files: dict[str, str] = {}

    async def ensure_patient(
        self, tenant_id: UUID, patient: HandoverPatient, *, key: str
    ) -> HandoverStep:
        if self.patient != "done":
            return HandoverStep(self.patient, problem="A person must choose the patient there.")  # pyright: ignore[reportArgumentType]
        if key in self.patients:
            return HandoverStep("done", self.patients[key], already=True)
        self.patients[key] = f"P-{len(self.patients) + 1}"
        return HandoverStep("done", self.patients[key], created=True)

    async def upload_document(
        self, tenant_id: UUID, patient_id: UUID, file: HandoverFile, *, key: str
    ) -> HandoverStep:
        if self.document != "done":
            return HandoverStep(self.document, problem="Filing on a patient is switched off.")  # pyright: ignore[reportArgumentType]
        if key in self.files:
            return HandoverStep("done", self.files[key], already=True)
        self.files[key] = f"D-{len(self.files) + 1}"
        return HandoverStep("done", self.files[key])


def _world(endpoint: Endpoint | None = None, *, on: bool = True, **settings: Any) -> World:
    world = World(level="automatic")
    world.set_settings(off=RMS_OFF, endpoint=endpoint, endpoint_on=on, **settings)
    return world


def _open(world: World, reason: str) -> list[Any]:
    return [i for i in world.store.needs.values() if i.state == "open" and i.reason == reason]


# ---- off by default ---------------------------------------------------------------------------


def test_off_for_every_organization_and_next_stage_is_unchanged() -> None:
    assert Settings().endpoint_on is False and Settings().endpoint is None
    assert Settings().stop() is None
    saved_off = Settings(endpoint=AFTER_REVIEW)
    assert saved_off.stop() is None
    for stage in STAGES[:-1]:
        assert next_stage(stage, saved_off) == next_stage(stage, Settings())
    on = replace(saved_off, endpoint_on=True)
    assert next_stage("review", on) == "done"
    assert not on.runs("schedule") and not on.runs("handover")
    # The steps a client switched on stay on in its default process.
    assert on.switched_on("handover")


async def test_an_endpoint_saved_but_off_changes_nothing() -> None:
    plain = _world()
    before = await plain.one()
    world = _world(AFTER_REVIEW, on=False)
    case = await world.one()
    assert (case.stage, case.state, case.reason) == (before.stage, before.state, before.reason)
    assert case.endpoint is None
    assert world.said(case) == plain.said(before)
    assert not _open(world, "endpoint_task")
    assert len(world.dme.orders) == len(plain.dme.orders) == 1


def test_settings_json_is_as_before_until_set() -> None:
    plain = settings_json(Settings())
    assert "endpoint" not in plain and "endpoint_on" not in plain
    kept = settings_from_json(settings_json(Settings(endpoint=AFTER_REVIEW, endpoint_on=True)))
    assert kept.endpoint == AFTER_REVIEW and kept.endpoint_on is True
    assert settings_from_json(plain).endpoint is None


# ---- on: the AI stops, a person takes over ---------------------------------------------------


async def test_on_the_ai_stops_after_review_and_the_person_task_is_raised_once() -> None:
    world = _world(AFTER_REVIEW)
    case = await world.one()
    assert (case.stage, case.state) == ("done", "done")
    # Hand over never ran: nothing was entered in the order system.
    assert not world.dme.orders
    run = case.endpoint
    assert run is not None and run.stopped_at == "review" and run.task_state == "open"
    assert run.words == "Stopped at: Review; waiting on: Create the sales order (intake role)"
    tasks = _open(world, "endpoint_task")
    assert len(tasks) == 1
    task = tasks[0]
    assert task.assigned_role == "intake" and task.due_at is not None
    assert task.sub == "intake" and "Create the sales order" in task.detail
    # Running the order again never raises a second task.
    again = await world.engine.advance(TENANT, case.id)
    assert again.endpoint == run and len(_open(world, "endpoint_task")) == 1
    # The order's path shows the steps after the endpoint as not run.
    path = {step.stage: step.state for step in path_of(case, world.store.agents[TENANT].settings)}
    assert path["handover"] == "skipped"

    done = await world.engine.resolve(TENANT, task.id, Resolution("done"), by=USER)
    assert done.endpoint is not None and done.endpoint.task_state == "done"
    assert done.endpoint.words.startswith("Stopped at: Review; done by a person:")
    assert (done.stage, done.state) == ("done", "done")


async def test_hand_over_of_the_patient_and_documents_enters_no_order() -> None:
    endpoint = Endpoint("handover", "patient_and_documents", SALES_ORDER)
    world = _world(endpoint)
    steps = Steps()
    world.engine.order_system = steps
    case = await world.one()
    assert (case.stage, case.state) == ("done", "done")
    assert not world.dme.orders
    run = case.endpoint
    assert run is not None and run.scope == "patient_and_documents"
    assert run.patient_ref == "P-1" and run.patient_created
    assert steps.patients == {f"case:{case.id}:patient": "P-1"}
    # No follow-up to the patient: nothing was set up.
    assert case.waiting_for == ""
    assert len(_open(world, "endpoint_task")) == 1


async def test_a_step_a_person_must_settle_stops_the_order_and_a_retry_resumes_it() -> None:
    endpoint = Endpoint("handover", "patient", SALES_ORDER)
    world = _world(endpoint)
    steps = Steps(patient="person")
    world.engine.order_system = steps
    case = await world.one()
    assert (case.stage, case.state, case.reason) == (
        "handover",
        "needs_person",
        "order_system_match",
    )
    item = world.open_item(case)
    assert {c.key for c in item.choices} == {"retry", "done_by_hand", "close"}
    assert not _open(world, "endpoint_task")

    steps.patient = "done"
    resumed = await world.engine.resolve(TENANT, item.id, Resolution("retry"), by=USER)
    assert (resumed.stage, resumed.state) == ("done", "done")
    assert resumed.endpoint is not None and resumed.endpoint.patient_ref == "P-1"
    assert len(steps.patients) == 1 and len(_open(world, "endpoint_task")) == 1


async def test_a_step_switched_off_is_a_configuration_gap_for_a_person() -> None:
    world = _world(Endpoint("handover", "patient"))
    world.engine.order_system = Steps(patient="off")
    case = await world.one()
    assert case.reason == "order_system_off"
    no_port = _world(Endpoint("handover", "patient"))
    stopped = await no_port.one()
    assert stopped.reason == "order_system_off"
    # By hand: the person added the patient there; the order finishes at the endpoint.
    item = no_port.open_item(stopped)
    done = await no_port.engine.resolve(TENANT, item.id, Resolution("done_by_hand"), by=USER)
    assert (done.stage, done.state) == ("done", "done")
    assert done.endpoint is not None and done.endpoint.stopped_at == "handover"
    assert done.endpoint.patient_ref == ""


async def test_a_failed_step_is_tried_again_later_with_the_same_key() -> None:
    world = _world(Endpoint("handover", "patient"))
    steps = Steps(patient="failed")
    world.engine.order_system = steps
    case = await world.one()
    assert (case.stage, case.state, case.retries) == ("handover", "waiting", 1)
    steps.patient = "done"
    world.later(minutes=2)
    await world.engine.run_due(TENANT)
    again = world.case(case)
    assert (again.stage, again.state) == ("done", "done")
    assert len(steps.patients) == 1


async def test_whole_order_scope_enters_the_order_as_before_then_raises_the_task() -> None:
    world = _world(Endpoint("handover", "order", SALES_ORDER))
    case = await world.one()
    assert len(world.dme.orders) == 1
    assert (case.stage, case.state, case.waiting_for) == ("done", "done", "follow_up")
    assert case.endpoint is not None and case.endpoint.scope == "order"
    assert len(_open(world, "endpoint_task")) == 1


# ---- the process ------------------------------------------------------------------------------


def _body(**extra: Any) -> dict[str, Any]:
    return {**process_body(BUILT_IN), **extra}


def test_a_process_without_an_endpoint_reads_and_writes_as_before() -> None:
    body = process_body(BUILT_IN)
    assert "endpoint" not in body
    assert process_body(process_of(body)) == body
    with_end = process_of(
        _body(endpoint={"stop_after": "handover", "scope": "patient_and_documents"})
    )
    assert with_end.endpoint == Endpoint("handover", "patient_and_documents")
    assert process_body(with_end)["endpoint"]["scope"] == "patient_and_documents"
    assert any("switched on" in w for w in process_warnings(with_end))


def test_nothing_may_follow_hand_over_as_a_custom_step_still() -> None:
    custom = {
        "key": "after_all",
        "label": "Afterwards",
        "kind": "person_task",
        "attach": "after",
        "stage": "handover",
    }
    with pytest.raises(ValidationError, match="nothing runs after Hand over"):
        process_of(_body(custom_steps=[custom]))
    with pytest.raises(ValidationError, match="nothing runs after Hand over"):
        process_of(
            _body(custom_steps=[custom], endpoint={"stop_after": "handover", "scope": "patient"})
        )


def test_an_endpoint_is_refused_where_it_cannot_be_kept() -> None:
    with pytest.raises(ValidationError):
        clean_endpoint(Endpoint("review", "patient"))
    with pytest.raises(ValidationError):
        clean_endpoint(Endpoint("sort", "order"))
    with pytest.raises(ValidationError):
        clean_endpoint(Endpoint("handover", "order", EndpointTask("")))
    with pytest.raises(ValidationError):
        endpoint_of({"stop_after": "handover", "scope": "everything"})
    with pytest.raises(ValidationError):
        clean_endpoint(Endpoint("handover", "order", EndpointTask("Task", "Not A Role!")))
    assert endpoint_words(AFTER_REVIEW) == (
        "The AI stops after Review. Then a person: Create the sales order (intake role)."
    )


async def test_a_process_endpoint_applies_only_while_the_organization_switch_is_on() -> None:
    body = {
        **process_body(default_process(Settings(off=RMS_OFF))),
        "endpoint": {"stop_after": "review", "scope": "order"},
    }
    off = _world(Endpoint("handover", "order"), on=False)
    off.approve_process(body)
    case = await off.one()
    assert case.endpoint is None and len(off.dme.orders) == 1

    on = _world(Endpoint("handover", "order"), on=True)
    on.approve_process(body)
    stopped = await on.one()
    assert stopped.endpoint is not None and stopped.endpoint.stopped_at == "review"
    assert not on.dme.orders


def test_the_run_keeps_through_json() -> None:
    run = EndpointRun(
        "handover",
        "handover",
        "patient_and_documents",
        datetime(2026, 12, 9, tzinfo=UTC),
        task_label="Create the sales order",
        task_role="intake",
        patient_ref="P-1",
        patient_created=True,
        files=2,
    )
    assert run_from(run_json(run)) == run
    assert run_from({"stopped_at": "nowhere"}) is None


# ---- settings, preview and switch ------------------------------------------------------------


async def test_the_preview_writes_nothing_and_says_what_changes() -> None:
    world = _world(on=False)
    case = await world.one()
    desk = EndpointDesk(world.store, now=lambda: world.clock)
    view = await desk.view(TENANT)
    assert view.on is False and view.words == EVERY_ORDER
    with pytest.raises(ValidationError):
        await desk.preview(TENANT, 20)
    before = dict(world.store.cases), len(world.store.needs), list(world.store.log)
    preview = await desk.preview(TENANT, 20, AFTER_REVIEW)
    assert (dict(world.store.cases), len(world.store.needs), list(world.store.log)) == before
    assert [c.case_id for c in preview.cases] == [case.id]
    assert preview.cases[0].act == "finished"
    with pytest.raises(ValidationError):
        await desk.preview(TENANT, 0, AFTER_REVIEW)


async def test_only_an_administrator_sets_and_switches_it_after_the_preview() -> None:
    world = _world(on=False)
    desk = EndpointDesk(world.store, now=lambda: world.clock)
    with pytest.raises(PermissionDeniedError):
        await desk.save(TENANT, MEMBER, AFTER_REVIEW, previewed=True)
    with pytest.raises(ValidationError):
        await desk.switch(TENANT, ADMIN, True, previewed=True)
    saved = await desk.save(TENANT, ADMIN, AFTER_REVIEW, previewed=False)
    assert saved.on is False and saved.endpoint == AFTER_REVIEW
    with pytest.raises(ValidationError):
        await desk.switch(TENANT, ADMIN, True, previewed=False)
    with pytest.raises(PermissionDeniedError):
        await desk.switch(TENANT, MEMBER, True, previewed=True)
    on = await desk.switch(TENANT, ADMIN, True, previewed=True)
    assert on.on is True
    # While on, a change needs the preview again.
    changed = Endpoint("handover", "patient", SALES_ORDER)
    with pytest.raises(ValidationError):
        await desk.save(TENANT, ADMIN, changed, previewed=False)
    assert (await desk.save(TENANT, ADMIN, changed, previewed=True)).endpoint == changed
    # The general settings save keeps it as it is.
    agent = world.store.agents[TENANT]
    await world.desk.save_settings(
        TENANT, ADMIN, replace(agent.settings, endpoint=None, endpoint_on=False), agent.branch
    )
    kept = world.store.agents[TENANT].settings
    assert kept.endpoint == changed and kept.endpoint_on is True
    off = await desk.switch(TENANT, ADMIN, False, previewed=False)
    assert off.on is False


async def test_the_configured_checks_get_the_cases_own_payer() -> None:
    asked: list[CasePayer | None] = []

    class Checks:
        async def run(
            self, tenant_id: UUID, order_id: UUID, *, payer: CasePayer | None = None
        ) -> ConfiguredResults:
            asked.append(payer)
            return ConfiguredResults(payer_fallback=payer.payer_id if payer else "")

    world = _world(configured_checks=True)
    world.engine.configured_checks = Checks()
    case = await world.one()
    assert asked and asked[0] is not None
    order = world.store.orders[case.order_id] if case.order_id else None
    assert order is not None
    assert asked[0].payer_id == (order.payer_id or case.payer_id)
    assert case.configured_checks is not None
    assert case.configured_checks.payer_fallback == asked[0].payer_id
