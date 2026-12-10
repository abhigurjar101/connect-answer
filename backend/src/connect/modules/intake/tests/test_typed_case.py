"""A case started from typed-in fields, with no document (a referral that came by phone, or
a test). It goes through the same steps as a fax: the same patient match, doctor check,
eligibility and order creation."""

from __future__ import annotations

from uuid import UUID

import pytest
import structlog

from connect.modules.intake.api.routes import router
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.typed_referral import TypedReferral
from connect.modules.intake.tests.fakes import TENANT, USER, World
from connect.platform.auth.permissions import EXTENSION
from connect.platform.common.errors import NotFoundError, ValidationError

STAFF = Actor(USER, administrator=False)
OTHER_TENANT = UUID("99999999-9999-4999-8999-999999999999")


def referral(**changes: object) -> TypedReferral:
    fields: dict[str, object] = {
        "patient_first_name": "Testa",
        "patient_last_name": "Sampleton",
        "patient_dob": "03/04/1957",
        "member_id": "ZZT0001234",
        "payer_name": "Sample Health Plan",
        "hcpcs_codes": ["E0601"],
        "physician_name": "Pat Exampleson",
        "physician_npi": "1999999984",
        "icd10_codes": ["G47.33"],
    }
    fields.update(changes)
    return TypedReferral(**fields)  # pyright: ignore[reportArgumentType]


def open_reasons(world: World, case: Case) -> list[str]:
    return [
        i.reason for i in world.store.needs.values() if i.case_id == case.id and i.state == "open"
    ]


async def test_a_typed_case_with_an_unknown_member_asks_about_the_insurance() -> None:
    world = World()
    case = await world.desk.start_typed(TENANT, STAFF, referral(member_id="UNKNOWN42"))
    case = world.case(case)
    # No document came, so the order waits for the prescription; coverage is checked ahead
    # meanwhile, as it is for a fax, and the payer not knowing the member is raised.
    assert case.patient_id is not None and case.order_id is not None
    items = [
        i
        for i in world.store.needs.values()
        if i.case_id == case.id and i.state == "open" and i.reason == "insurance_problem"
    ]
    assert len(items) == 1
    assert items[0].stage == "eligibility"
    assert "did not know this member" in items[0].detail


async def test_a_typed_case_with_valid_data_goes_through_the_same_steps() -> None:
    world = World()
    case = world.case(await world.desk.start_typed(TENANT, STAFF, referral()))
    # The patient was matched or created and the order made by the engine's own steps.
    assert case.patient_id is not None
    assert case.order_id is not None
    assert case.payer_id == "SHP01"
    assert "insurance_problem" not in open_reasons(world, case)
    # Nothing was sent by a typed document: the order waits for what only a document gives.
    assert case.stage == "documents"
    assert world.patient(case.patient_id).details.last_name.casefold() == "sampleton"


async def test_a_typed_case_has_no_document_and_says_so() -> None:
    world = World()
    case = world.case(await world.desk.start_typed(TENANT, STAFF, referral()))
    fax = await world.store.get_fax(TENANT, case.fax_id)
    assert fax is not None
    assert fax.source == "typed"
    assert case.documents == ()
    assert "case:typed" in case.marks
    kept = await world.files.get(key=fax.file_key)
    assert kept == b"Typed in by staff. There is no source document."


async def test_the_doctor_check_runs_on_a_typed_case() -> None:
    world = World()
    case = world.case(await world.desk.start_typed(TENANT, STAFF, referral()))
    # The directory step ran: the doctor typed in is on file, as one read from a fax is.
    doctors = await world.directory.people_like(TENANT, npi="1999999984", phone="", fax="")
    assert [d.npi for d in doctors] == ["1999999984"]
    assert any(m.startswith("doctor:") for m in case.marks)


@pytest.mark.parametrize(
    "changes",
    [
        {"patient_last_name": " "},
        {"member_id": ""},
        {"payer_name": ""},
        {"hcpcs_codes": []},
        {"physician_name": ""},
        {"patient_dob": "not a date"},
    ],
)
async def test_a_typed_case_missing_a_needed_field_is_refused_and_nothing_is_kept(
    changes: dict[str, object],
) -> None:
    world = World()
    with pytest.raises(ValidationError):
        await world.desk.start_typed(TENANT, STAFF, referral(**changes))
    assert world.store.cases == {}
    assert world.store.faxes == {}


async def test_an_organization_without_the_employee_cannot_start_a_typed_case() -> None:
    world = World()
    with pytest.raises(NotFoundError):
        await world.desk.start_typed(OTHER_TENANT, STAFF, referral())
    assert world.store.cases == {}


def test_the_route_needs_the_orders_permission_at_write_level() -> None:
    route = next(r for r in router.routes if getattr(r, "path", "").endswith("/cases/typed"))
    declared = getattr(route, "openapi_extra", None) or {}
    assert declared[EXTENSION] == [{"code": "intake.orders", "level": "write"}] or declared[
        EXTENSION
    ] == {"code": "intake.orders", "level": "write"}


async def test_no_patient_data_is_logged() -> None:
    world = World()
    with structlog.testing.capture_logs() as captured:
        case = world.case(await world.desk.start_typed(TENANT, STAFF, referral()))
    lines = [line.text for line in world.store.log] + [str(entry) for entry in captured]
    assert lines
    for secret in ("Testa", "Sampleton", "1957", "ZZT0001234", "1999999984"):
        assert not any(secret in line for line in lines), secret
    assert case.id is not None
