"""GF15 end to end: RMS's initial Intake workflow against GF16's fake order system.

Receive the fax; documents; identify the patient, the doctor and the order type;
qualification; exceptions; find or add the patient in the order system; file the documents
on that patient; STOP; a person creates the sales order. Through Intake's engine, the host's
`IntakeOrderSystem` adapter, `integrations`' `EmrService` (memory store) and `FakeEmr`. No
outside call. Synthetic data only.

Also: a re-run after an exception is resolved adds nothing twice, and two organizations set
up differently each keep their own way.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from uuid import uuid4

from connect.composition.intake.order_system import IntakeOrderSystem
from connect.integrations.dme.fake_emr import FakeEmr
from connect.integrations.ports import EditedDocument
from connect.modules.intake.domain.case import Resolution
from connect.modules.intake.domain.workflow import Endpoint, EndpointTask, Stage
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.modules.integrations.application.emr import EmrService
from connect.modules.integrations.tests.test_emr import MemoryEmrStore, Tasks

RMS_OFF: frozenset[Stage] = frozenset({"same_similar", "authorization", "registration", "schedule"})
RMS = Endpoint(
    "handover",
    "patient_and_documents",
    EndpointTask("Create the sales order", "intake", "Create it from the filed documents."),
)
PATIENT_STEPS = ["patients.search", "patients.create"]


class Pages:
    """Cuts a fax to a document's pages: here, a copy marked with the pages kept."""

    def keep(self, data: bytes, content_type: str, *, pages: Sequence[int]) -> EditedDocument:
        marked = data + b" [pages " + ",".join(map(str, pages)).encode() + b"]"
        return EditedDocument(marked, "application/pdf", len(pages))


def _rms(fake: FakeEmr) -> tuple[World, EmrService, Tasks]:
    world = World(level="automatic")
    world.engine._outside = replace(world.outside, editor=Pages())  # pyright: ignore[reportPrivateUsage, reportArgumentType]
    world.set_settings(off=RMS_OFF, endpoint=RMS, endpoint_on=True)
    tasks = Tasks()
    service = EmrService(MemoryEmrStore(), system=fake, tasks=tasks, now=lambda: world.clock)
    world.engine.order_system = IntakeOrderSystem(service)
    return world, service, tasks


async def _switch(service: EmrService, *ops: str) -> None:
    await service.set_enabled(TENANT, USER, list(ops))


def _open(world: World, reason: str) -> int:
    return sum(1 for i in world.store.needs.values() if i.state == "open" and i.reason == reason)


async def test_rms_initial_workflow_runs_to_the_stop_and_a_person_takes_the_order() -> None:
    fake = FakeEmr()
    world, service, _ = _rms(fake)
    await _switch(service, *PATIENT_STEPS, "documents.to_patient")
    case = await world.one()

    # The AI's part is complete: it stopped after Hand over, nothing later ran.
    assert (case.stage, case.state) == ("done", "done")
    assert case.patient_id is not None and case.documents
    run = case.endpoint
    assert run is not None and run.scope == "patient_and_documents"
    assert run.words == "Stopped at: Hand over; waiting on: Create the sales order (intake role)"
    # The patient is in the order system once, with the documents on it; no order entered.
    patients = fake.patients(TENANT)
    assert len(patients) == 1 and run.patient_ref == patients[0].id and run.patient_created
    files = fake.files(TENANT)
    assert len(files) == run.files == len(case.documents)
    assert all(f.patient_id == patients[0].id and not f.order_id for f in files)
    assert not world.dme.orders and not fake.orders(TENANT)
    # A person creates the sales order: one task, for the intake role.
    assert _open(world, "endpoint_task") == 1
    task = next(i for i in world.store.needs.values() if i.reason == "endpoint_task")
    assert task.assigned_role == "intake"
    done = await world.engine.resolve(TENANT, task.id, Resolution("done"), by=USER)
    assert done.endpoint is not None and done.endpoint.task_state == "done"
    assert _open(world, "endpoint_task") == 0


async def test_a_rerun_after_the_exception_is_resolved_adds_nothing_twice() -> None:
    fake = FakeEmr()
    world, service, tasks = _rms(fake)
    # Filing documents is switched off at first: a configuration gap for a person.
    await _switch(service, *PATIENT_STEPS)
    case = await world.one()
    assert (case.stage, case.state, case.reason) == ("handover", "needs_person", "order_system_off")
    assert len(fake.patients(TENANT)) == 1 and not fake.files(TENANT)
    assert tasks.raised  # GF16's own item on the record, beside Intake's.
    item = world.open_item(case)

    # Resolved: the client switches filing on, and the person tries again.
    await _switch(service, *PATIENT_STEPS, "documents.to_patient")
    resumed = await world.engine.resolve(TENANT, item.id, Resolution("retry"), by=USER)
    assert (resumed.stage, resumed.state) == ("done", "done")
    assert len(fake.patients(TENANT)) == 1
    filed = len(fake.files(TENANT))
    assert filed == len(resumed.documents)
    assert resumed.endpoint is not None and not resumed.endpoint.patient_created

    # Run again (the scheduler, a second advance): nothing is added twice, one task.
    again = await world.engine.advance(TENANT, case.id)
    assert again.endpoint == resumed.endpoint
    assert len(fake.patients(TENANT)) == 1 and len(fake.files(TENANT)) == filed
    assert _open(world, "endpoint_task") == 1
    assert fake.calls.count("patients.create") == 1


async def test_a_second_order_for_the_same_patient_reuses_the_patient_there() -> None:
    fake = FakeEmr()
    world, service, _ = _rms(fake)
    await _switch(service, *PATIENT_STEPS, "documents.to_patient")
    first = await world.one()
    # A second order for the same patient: a person says it is a new order (an existing
    # exception, unchanged), and the AI runs it to the stop.
    asked = await world.one(CPAP_FAX.replace("E0601", "E0562"))
    assert asked.reason == "which_order"
    second = await world.engine.resolve(
        TENANT, world.open_item(asked).id, Resolution("new"), by=USER
    )
    assert (second.stage, second.state) == ("done", "done")
    assert first.patient_id == second.patient_id
    assert len(fake.patients(TENANT)) == 1
    assert second.endpoint is not None and not second.endpoint.patient_created


async def test_two_organizations_set_up_differently_each_keep_their_own_way() -> None:
    fake = FakeEmr()
    rms, service, _ = _rms(fake)
    await _switch(service, *PATIENT_STEPS, "documents.to_patient")
    other = World(level="automatic")  # its own database; the endpoint never switched on
    other.set_settings(off=RMS_OFF, endpoint=RMS, endpoint_on=False)
    stopped = await rms.one()
    whole = await other.one()
    assert stopped.endpoint is not None and not rms.dme.orders
    assert whole.endpoint is None and len(other.dme.orders) == 1
    assert _open(other, "endpoint_task") == 0
    # The fake keeps each client's records apart.
    assert not fake.patients(uuid4())
