"""GF15: Intake's `OrderSystemSteps` port, wired to GF16's order-system operations.

Intake's hand-over of the patient (and the documents) only, instead of the whole order,
asks `integrations`' `EmrService`:

- `ensure_patient`: the patient there, found or added, on our patient's record
  (`contact`), so a second order for the same patient reuses it. A record already linked is
  never added again.
- `upload_document`: one of the case's documents on that patient, on the document's own
  record (`intake_document`, a stable id per case and document).

Every step runs only when the client switched it on (Integrations > Order system) and its
system offers it. A step that cannot run becomes a "Needs you" item of `integrations` on the
record (kind `order_system`), and Intake stops the order with its own item; the history
keeps every attempt. No patient data is logged here.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.integrations.ports import DmeSystem
from connect.modules.intake.application.ports import (
    HandoverFile,
    HandoverPatient,
    HandoverState,
    HandoverStep,
    OrderSystemSteps,
)
from connect.modules.integrations.application.emr import (
    Actor,
    DocumentAsk,
    EmrService,
    OperationResult,
    PatientAsk,
    RecordRef,
)

PATIENT_RECORD = "contact"
"""Our patient, as `contacts` keeps it."""
DOCUMENT_RECORD = "intake_document"
"""One of an Intake case's documents."""
INTAKE = Actor(module="intake")


def step_of(result: OperationResult) -> HandoverStep:
    state: HandoverState
    if result.state == "done":
        state = "done"
    elif result.state == "needs_person":
        state = "person"
    elif result.state in ("not_enabled", "not_supported"):
        state = "off"
    else:
        state = "failed"
    return HandoverStep(
        state=state,
        external_id=result.external_id,
        already=result.already,
        created=result.patient == "created" and not result.already,
        problem=result.problem,
    )


class IntakeOrderSystem:
    """`OrderSystemSteps` over an `EmrService`."""

    def __init__(self, service: EmrService) -> None:
        self._emr = service

    async def ensure_patient(
        self, tenant_id: UUID, patient: HandoverPatient, *, key: str
    ) -> HandoverStep:
        result = await self._emr.ensure_patient(
            tenant_id,
            PatientAsk(
                record=RecordRef(PATIENT_RECORD, patient.patient_id),
                first_name=patient.first_name,
                last_name=patient.last_name,
                birth_date=patient.birth_date,
                member_id=patient.member_id,
                payer_id=patient.payer_id,
                values=dict(patient.values),
            ),
            key=key,
            actor=INTAKE,
        )
        return step_of(result)

    async def upload_document(
        self, tenant_id: UUID, patient_id: UUID, file: HandoverFile, *, key: str
    ) -> HandoverStep:
        result = await self._emr.upload_document(
            tenant_id,
            DocumentAsk(
                record=RecordRef(DOCUMENT_RECORD, file.document_id),
                patient=RecordRef(PATIENT_RECORD, patient_id),
                name=file.name,
                content_type=file.content_type,
                data=file.data,
                kind=file.kind,
                folder=file.folder,
            ),
            key=key,
            actor=INTAKE,
        )
        return step_of(result)


def intake_order_system(session: AsyncSession, system: DmeSystem | None) -> OrderSystemSteps:
    """On a tenant's session, for the connector Intake hands over to (Bonafide, the local
    "try it" fake, the simulator, or none)."""
    # Imported here: `hosts.emr` reaches the work queue's host.
    from connect.composition.integrations.emr import emr_service

    return IntakeOrderSystem(emr_service(session, system))
