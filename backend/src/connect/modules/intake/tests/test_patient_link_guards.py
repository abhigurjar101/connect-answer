"""Review fixes on the patient links: the date-of-birth lock, the once-only rating, the old
setup-time form, the page before the date of birth, one setup time per request, and the
pictures a patient sends. All data is invented."""

from __future__ import annotations

import io
import struct
import zlib
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import pytest
from PIL import Image

from connect.integrations.ports import PaymentState
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.patient import (
    BLOCKED,
    LOCKED,
    PatientDesk,
)
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.domain.images import card_image, drawn_signature
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.domain.paperwork import Signature
from connect.modules.intake.infrastructure.form_pdf import PillowFormPrinter
from connect.modules.intake.tests.fakes import TENANT, USER, SimplePayments, World
from connect.platform.common.errors import PermissionDeniedError, ValidationError

DOB = "03/04/1957"
WRONG = "01/01/1960"
ADMIN = Actor(USER, administrator=True)


def _desk(world: World) -> PatientDesk:
    return PatientDesk(world.store, world.engine, now=lambda: world.clock, outside=world.outside)


async def _registered(world: World) -> Case:
    case = await world.one()
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.patient_id is not None
    await world.patients.save_consent(
        TENANT, case.patient_id, Consent(text=True, phone="5550100142")
    )
    item = world.open_item(case)
    await world.engine.resolve(TENANT, item.id, Resolution("retry", {}), by=USER)
    return world.case(case)


async def _wrong(desk: PatientDesk, case: Case, times: int) -> None:
    for _ in range(times):
        with pytest.raises(PermissionDeniedError, match="does not match"):
            await desk.verify(TENANT, case.id, "register", birth_date=WRONG)


# ---- the date-of-birth lock (D1, D2) ------------------------------------------------------


async def test_five_wrong_tries_lock_the_link_for_30_minutes_then_it_works() -> None:
    world = World()
    case = await _registered(world)
    desk = _desk(world)
    await _wrong(desk, case, 5)
    # Locked: even the right date is refused, and nothing more is counted.
    with pytest.raises(PermissionDeniedError) as refused:
        await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    assert refused.value.message == LOCKED
    world.later(minutes=31)
    _page, journey = await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    assert journey.first_name
    # Only the count is written: the case keeps no mark of the tries.
    assert not any(mark.startswith("wrong_birth_date") for mark in world.case(case).marks)


async def test_a_right_date_clears_the_tries_in_a_row() -> None:
    world = World()
    case = await _registered(world)
    desk = _desk(world)
    await _wrong(desk, case, 4)
    await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    assert world.store.guards[(TENANT, case.id)].wrong == 0
    # Four more wrong tries do not lock it: the count started again.
    await _wrong(desk, case, 4)
    await desk.verify(TENANT, case.id, "register", birth_date=DOB)


async def test_fifteen_wrong_tries_in_a_day_lock_it_until_staff_send_a_new_link() -> None:
    world = World()
    case = await _registered(world)
    desk = _desk(world)
    for _ in range(3):
        await _wrong(desk, case, 5)
        world.later(minutes=31)
    with pytest.raises(PermissionDeniedError) as refused:
        await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    assert refused.value.message == BLOCKED
    # Waiting does not help.
    world.later(hours=3)
    with pytest.raises(PermissionDeniedError):
        await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    # Staff send a new link: the lock is gone.
    world.clock = world.clock.replace(hour=15, minute=0)
    await world.messages.new_link(TENANT, ADMIN, case.id)
    _page, journey = await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    assert journey.first_name


async def test_the_days_count_starts_again_after_a_day() -> None:
    world = World()
    case = await _registered(world)
    desk = _desk(world)
    for _ in range(2):
        await _wrong(desk, case, 5)
        world.later(minutes=31)
    world.later(days=1)
    await _wrong(desk, case, 5)
    world.later(minutes=31)
    await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    assert world.store.guards[(TENANT, case.id)].today == 5


# ---- the once-only rating (D9) -------------------------------------------------------------


async def test_a_rating_is_taken_once() -> None:
    world = World()
    case = await _registered(world)
    desk = _desk(world)
    await desk.feedback(TENANT, case.id, rating=5)
    await desk.feedback(TENANT, case.id, rating=1)
    rated = [line for line in world.said(case) if line.startswith("The patient rated")]
    assert rated == ["The patient rated the setup 5 out of 5."]


# ---- the old setup-time form (D8) ----------------------------------------------------------


async def test_the_patients_words_for_a_setup_time_are_in_a_sealed_note_not_the_activity() -> None:
    world = World()
    case = await _registered(world)
    case = await world.engine.event(TENANT, case.id, "registered")
    await _desk(world).schedule(
        TENANT, case.id, birth_date=DOB, preferred="Tuesday morning after my shift at Acme"
    )
    assert not any("Acme" in line for line in world.said(case))
    assert "The patient asked for a setup time. See the notes." in world.said(case)
    notes = [note for note in world.store.note_rows.values() if note.case_id == case.id]
    assert [note.text for note in notes] == [
        "The patient asked for this setup time: Tuesday morning after my shift at Acme."
    ]


# ---- the page before the date of birth (D11) ----------------------------------------------


class CountingPayments(SimplePayments):
    def __init__(self) -> None:
        super().__init__(pays=False)
        self.asked = 0

    def status(self, session_id: str) -> PaymentState:
        self.asked += 1
        return super().status(session_id)


async def test_the_page_before_the_date_of_birth_does_not_ask_the_payment_provider() -> None:
    world = World()
    payments = CountingPayments()
    world.outside = replace(world.outside, payments=payments)
    case = await _registered(world)
    desk = _desk(world)
    await desk.pay(TENANT, case.id, "register", birth_date=DOB)
    asked = payments.asked
    saved = dict(world.store.payment_rows)
    await desk.page(TENANT, case.id, "register")
    assert payments.asked == asked
    assert world.store.payment_rows == saved
    # Once the date of birth matched, it is asked again.
    await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    assert payments.asked == asked + 1


# ---- one setup time per request (D7) -------------------------------------------------------


async def test_a_setup_request_holds_its_time_while_it_counts() -> None:
    world = World()
    case = await _registered(world)
    case = await world.engine.event(TENANT, case.id, "registered")
    desk = _desk(world)
    _page, journey = await desk.verify(TENANT, case.id, "schedule", birth_date=DOB)
    slot = journey.slots[0]
    await desk.setup(
        TENANT,
        case.id,
        "schedule",
        birth_date=DOB,
        kind="clinic",
        starts_at=slot.starts_at,
        address="",
        reminder=False,
    )
    assert world.store.slot_locks == [slot.starts_at]


# ---- the pictures a patient sends (D5) -----------------------------------------------------


def _png(size: tuple[int, int]) -> bytes:
    out = io.BytesIO()
    Image.new("L", size, 255).save(out, format="PNG")
    return out.getvalue()


def _png_header_only(width: int, height: int) -> bytes:
    """A PNG that claims a size and has no picture data: small, and it cannot be decoded."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b""))
        + chunk(b"IEND", b"")
    )


def test_a_drawn_signature_is_decoded_and_its_size_checked_when_signing() -> None:
    assert drawn_signature(_png((600, 180))) == _png((600, 180))
    with pytest.raises(ValidationError, match="too big"):
        drawn_signature(_png((2400, 200)))
    with pytest.raises(ValidationError, match="could not be read"):
        drawn_signature(_png_header_only(600, 180))
    with pytest.raises(ValidationError):
        drawn_signature(_png_header_only(60000, 60000))


def test_a_card_photo_that_claims_a_huge_size_is_refused() -> None:
    with pytest.raises(ValidationError, match="too big"):
        card_image(_png_header_only(11000, 6000))
    # So big Pillow calls it a decompression bomb: refused as a photo that cannot be used.
    with pytest.raises(ValidationError, match="could not use"):
        card_image(_png_header_only(20000, 20000))
    assert card_image(_png((400, 250))) == "image/png"


def test_a_drawing_that_cannot_be_read_prints_as_no_drawing() -> None:
    signature = Signature(
        id=UUID(int=7),
        tenant_id=TENANT,
        case_id=UUID(int=8),
        document="assignment_of_benefits",
        text="SAMPLE\nI agree.",
        version_hash="0" * 64,
        template_version=0,
        name="Testa Sampleton",
        drawing=_png_header_only(60000, 60000),
        signed_at=datetime(2026, 11, 24, 15, 0, tzinfo=UTC),
    )
    data = PillowFormPrinter().signed(signature, client_name="Sample", time_zone="UTC")
    assert data.startswith(b"%PDF")
