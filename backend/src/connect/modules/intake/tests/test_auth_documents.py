"""Intake's own authorization submissions log what went, like a person's logged
submission (W7, 1 December 2026): the portal and the units asked for on a portal request
(which carries no documents), and on a fax packet the document kinds with their pages.
Sample data only."""

from __future__ import annotations

from uuid import UUID

from connect.modules.coverage.domain.authorizations import AuthLogLine
from connect.modules.intake.domain.authorization import (
    PacketPart,
    packet_documents,
    requested_words,
)
from connect.modules.intake.domain.case import Case
from connect.modules.intake.tests.fakes import World
from connect.modules.intake.tests.test_authorization import (
    _set_payer,  # pyright: ignore[reportPrivateUsage]
    _with_pictures,  # pyright: ignore[reportPrivateUsage]
)

FAX = UUID("77777777-7777-4777-8777-777777777777")


def _lines(world: World, case: Case, action: str) -> list[AuthLogLine]:
    return [
        line for line in world.auth_store.log if line.case_id == case.id and line.action == action
    ]


def test_packet_documents_and_the_units_asked_for() -> None:
    parts = (
        PacketPart(FAX, "prescription", (1,)),
        PacketPart(FAX, "study", (2, 3)),
        PacketPart(FAX, "prescription", (4,)),
    )
    assert packet_documents(parts) == (("prescription", "study"), (2, 2))
    assert (
        requested_words([("E0601", 1), ("A7030", 2)], 13)
        == "1 unit E0601, 2 units A7030, 13 months"
    )
    assert requested_words([("E0601", 1)], 99) == "1 unit E0601, lifetime need"
    assert requested_words([("E0601", 1)], None) == "1 unit E0601"


async def test_a_portal_submission_logs_the_portal_and_the_units() -> None:
    world = World()
    case = await world.one()
    [line] = _lines(world, case, "submitted")
    assert line.portal in ("Availity", "Payer portal")
    assert line.units_requested.startswith("1 unit E0601")
    assert line.documents == () and line.document_pages == ()
    assert "No documents go with a portal request" in line.result


async def test_a_fax_packet_logs_each_document_kind_with_its_pages() -> None:
    world = World()
    _with_pictures(world)
    _set_payer(world, route="fax", auth_fax="5550100300")
    case = await world.one()
    [line] = _lines(world, case, "fax_sent")
    # The cover sheet is not a document; the prescription and the study went, a page each.
    assert line.documents == ("prescription", "study")
    assert line.document_pages == (1, 1)
    assert line.units_requested.startswith("1 unit E0601")
    assert line.by is None, "Intake itself, not a person"
