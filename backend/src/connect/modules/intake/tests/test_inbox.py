"""The fax inbox: the kind of a whole fax, the queues for documents that are not orders,
near copies set aside, junk taken back, and search and filters."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from uuid import UUID

import pytest

from connect.integrations.ports import DocumentText, SortedPage
from connect.modules.intake.application.inbox import InboxQuery
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.domain.inbox import (
    DEFAULT_QUEUES,
    SET_ASIDE_JUNK,
    InboxQueue,
    clean_queues,
    first_pages_print,
    matches,
    whole_fax_kind,
)
from connect.modules.intake.domain.orders import DOCUMENT_KINDS
from connect.modules.intake.infrastructure.repository import settings_from_json, settings_json
from connect.modules.intake.infrastructure.simulators import KeywordSorter, TextWords
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.platform.common.errors import ConflictError, PermissionDeniedError, ValidationError

OWNER = UUID("44444444-4444-4444-8444-444444444444")
SENDER = "5550102000 (faxes@service.example)"

RECORDS = (
    "MEDICAL RECORDS REQUEST\nPlease send the records for the patient below.\n"
    "Patient: Testa Sampleton\n"
)
SIGNED = "SIGNED COPY ATTACHED\nThe form you sent us.\nThank you.\n"
REMITTANCE = "EXPLANATION OF BENEFITS\nClaim summary for last month.\n"
PAYER = "PROVIDER BULLETIN\nChanges to how claims are sent next year.\n"
JUNK = "SPECIAL OFFER\nLimited time offer on office supplies.\nReply STOP to unsubscribe.\n"
BODY_ONLY = "Hello\nThank you\nAttached is the explanation of benefits for last month.\n"
STAMPED = (
    "Fax received 11/23/2026 {time}  page 1 of 1\nMEDICAL RECORDS REQUEST\n"
    "Patient: Testa Sampleton\n"
)


def _words(text: str) -> DocumentText:
    return TextWords().read(data=text.encode(), content_type="text/plain")


async def _email(
    world: World, text: str, *, sender: str = SENDER, subject: str = "", note: str = ""
) -> list[Case]:
    fax = await world.engine.receive(
        TENANT,
        data=text.encode(),
        content_type="text/plain",
        source="email",
        sender=sender,
        subject=subject,
        cover_note=note,
    )
    cases = await world.engine.sort(TENANT, fax.id)
    return [await world.engine.advance(TENANT, case.id) for case in cases]


async def _one_email(world: World, text: str, **more: str) -> Case:
    cases = await _email(world, text, **more)
    assert len(cases) == 1
    return cases[0]


# ---- 1. kind detection ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        (RECORDS, "records_request"),
        (SIGNED, "signed_form"),
        (REMITTANCE, "remittance"),
        (PAYER, "payer_letter"),
        (JUNK, "marketing_junk"),
    ],
)
def test_keywords_sort_each_inbox_kind_by_the_heading(text: str, kind: str) -> None:
    found = KeywordSorter().sort(text=_words(text), kinds=DOCUMENT_KINDS)
    assert [(page.kind, page.sure) for page in found] == [(kind, True)]


def test_an_orders_own_heading_comes_before_an_inbox_word() -> None:
    text = "DME ORDER FORM\nPlease find the signed copy attached\n"
    found = KeywordSorter().sort(text=_words(text), kinds=DOCUMENT_KINDS)
    assert found[0].kind == "prescription"


def test_the_whole_fax_kind() -> None:
    assert whole_fax_kind(["cover_sheet", "remittance", "other"]) == "remittance"
    assert whole_fax_kind(["records_request", "prescription"]) is None
    assert whole_fax_kind(["remittance", "payer_letter"]) == "mixed"
    assert whole_fax_kind(["other"]) is None
    assert whole_fax_kind(["authorization_reply"]) is None


@pytest.mark.parametrize(
    ("text", "kind", "queue"),
    [
        (RECORDS, "records_request", "Records requests"),
        (SIGNED, "signed_form", "Signed forms"),
        (REMITTANCE, "remittance", "Remittances"),
        (PAYER, "payer_letter", "Payer letters"),
    ],
)
async def test_a_sure_inbox_kind_goes_to_its_queue(text: str, kind: str, queue: str) -> None:
    world = World()
    case = await world.one(text)
    assert (case.kind, case.stage, case.state, case.reason) == (
        kind,
        "sort",
        "needs_person",
        "inbox_document",
    )
    item = world.open_item(case)
    assert f"Sent to {queue}." in item.detail
    assert [c.key for c in item.choices] == [
        "is_an_order",
        "file_document",
        "document_done",
        "junk",
    ]
    assert item.assigned_to is None


async def test_a_queue_item_goes_to_the_queues_owner_by_the_clients_name() -> None:
    world = World()
    world.set_settings(
        inbox_queues=clean_queues([InboxQueue("records_request", "Chart requests", OWNER)])
    )
    case = await world.one(RECORDS)
    item = world.open_item(case)
    assert item.assigned_to == OWNER
    assert "Sent to Chart requests." in item.detail


async def test_junk_is_set_aside_kept_and_can_be_taken_back() -> None:
    world = World()
    case = await world.one(JUNK)
    assert case.state == "closed" and SET_ASIDE_JUNK in case.marks
    assert not [i for i in world.store.needs.values() if i.case_id == case.id]
    assert world.store.faxes[case.fax_id].state == "sorted"
    back = await world.desk.inbox.take_back(TENANT, case.id)
    assert (back.state, back.reason) == ("needs_person", "unknown_fax")
    assert SET_ASIDE_JUNK not in back.marks
    with pytest.raises(ConflictError):
        await world.desk.inbox.take_back(TENANT, case.id)


async def test_a_kind_found_only_in_the_body_goes_to_a_person_with_the_kinds() -> None:
    world = World()
    case = await world.one(BODY_ONLY)
    assert (case.kind, case.reason) == ("remittance", "unknown_fax")
    item = world.open_item(case)
    assert "This may be: remittance or eob." in item.detail
    keys = [c.key for c in item.choices]
    assert keys[:2] == ["not_an_order", "is_an_order"]
    assert "kind:remittance" in keys and "kind:marketing_junk" in keys
    case = await world.engine.resolve(TENANT, item.id, Resolution("kind:payer_letter"), by=USER)
    assert (case.kind, case.reason) == ("payer_letter", "inbox_document")
    assert world.open_item(case).reason == "inbox_document"


async def test_a_person_can_name_a_fax_junk() -> None:
    world = World()
    case = await world.one(BODY_ONLY)
    item = world.open_item(case)
    case = await world.engine.resolve(TENANT, item.id, Resolution("kind:marketing_junk"), by=USER)
    assert case.state == "closed" and SET_ASIDE_JUNK in case.marks


async def test_an_unknown_choice_is_refused() -> None:
    world = World()
    case = await world.one(BODY_ONLY)
    item = world.open_item(case)
    with pytest.raises(ValidationError):
        await world.engine.resolve(TENANT, item.id, Resolution("kind:invoice"), by=USER)


class Proposing:
    """A model sorter stand-in: it proposes one kind for every page."""

    method = "model_sort"

    def __init__(self, kind: str) -> None:
        self._kind = kind

    def sort(self, *, text: DocumentText, kinds: Sequence[str]) -> Sequence[SortedPage]:
        return [SortedPage(page.number, self._kind) for page in text.pages]


def _with_model(world: World, kind: str) -> None:
    world.engine._outside = replace(  # pyright: ignore[reportPrivateUsage]
        world.outside, sorter=Proposing(kind), check_sorter=KeywordSorter()
    )


async def test_the_models_kind_needs_the_kinds_words_on_the_page() -> None:
    world = World()
    _with_model(world, "payer_letter")
    case = await world.one("Hello\nPlease call us back about the invoice.\n")
    assert (case.kind, case.reason) == ("payer_letter", "unknown_fax")
    assert "were not found" in case.detail


async def test_the_models_kind_with_the_words_goes_to_its_queue() -> None:
    world = World()
    _with_model(world, "payer_letter")
    case = await world.one(PAYER)
    assert (case.kind, case.reason) == ("payer_letter", "inbox_document")


async def test_an_order_is_still_an_order() -> None:
    world = World()
    case = await world.one(CPAP_FAX)
    assert case.kind == "new_order"
    assert case.reason != "inbox_document"


# ---- 2. the queue's actions -------------------------------------------------------------


async def test_it_is_an_order_after_all_reads_the_fax() -> None:
    world = World()
    case = await world.one(RECORDS)
    item = world.open_item(case)
    case = await world.engine.resolve(TENANT, item.id, Resolution("is_an_order"), by=USER)
    assert case.kind == "new_order"
    assert case.stage != "sort"


async def test_done_closes_the_document() -> None:
    world = World()
    case = await world.one(REMITTANCE)
    item = world.open_item(case)
    case = await world.engine.resolve(TENANT, item.id, Resolution("document_done"), by=USER)
    assert case.state == "closed" and "inbox:done" in case.marks
    assert world.store.needs[item.id].resolved_by == USER


async def test_junk_from_a_queue_is_set_aside() -> None:
    world = World()
    case = await world.one(PAYER)
    item = world.open_item(case)
    case = await world.engine.resolve(TENANT, item.id, Resolution("junk"), by=USER)
    assert case.state == "closed" and SET_ASIDE_JUNK in case.marks


async def test_filing_on_an_open_order_puts_the_pages_on_it() -> None:
    world = World()
    order_case = await world.one(CPAP_FAX)
    assert order_case.order_id is not None
    case = await world.one(SIGNED)
    item = world.open_item(case)
    case = await world.engine.resolve(
        TENANT,
        item.id,
        Resolution("file_document", {"order_id": str(order_case.order_id)}),
        by=USER,
    )
    assert case.state == "closed" and case.filed_on == order_case.order_id
    target = world.case(order_case)
    assert any(d.kind == "signed_form" for d in target.documents)


async def test_filing_on_a_patient_keeps_the_patient() -> None:
    world = World()
    order_case = await world.one(CPAP_FAX)
    assert order_case.patient_id is not None
    case = await world.one(RECORDS)
    item = world.open_item(case)
    case = await world.engine.resolve(
        TENANT,
        item.id,
        Resolution("file_document", {"patient_id": str(order_case.patient_id)}),
        by=USER,
    )
    assert case.state == "closed" and case.patient_id == order_case.patient_id


async def test_filing_needs_a_patient_or_an_order() -> None:
    world = World()
    case = await world.one(RECORDS)
    item = world.open_item(case)
    with pytest.raises(ValidationError):
        await world.engine.resolve(TENANT, item.id, Resolution("file_document"), by=USER)


# ---- 3. near copies ---------------------------------------------------------------------


def test_the_fingerprint_leaves_out_the_fax_machines_stamp() -> None:
    first = first_pages_print([STAMPED.format(time="10:31").splitlines()])
    again = first_pages_print([STAMPED.format(time="14:02").splitlines()])
    other = first_pages_print([STAMPED.replace("Sampleton", "Fixture").splitlines()])
    assert first and first == again and first != other


async def test_a_near_copy_is_set_aside_and_released_by_a_person() -> None:
    world = World()
    first = await _one_email(world, STAMPED.format(time="10:31"))
    world.later(hours=2)
    assert await _email(world, STAMPED.format(time="12:31")) == []
    copy = max(world.store.faxes.values(), key=lambda fax: fax.received_at)
    assert copy.state == "copy" and copy.copy_of == first.fax_id
    page = await world.desk.inbox.list(TENANT, InboxQuery(status="set_aside"))
    assert [entry.fax.id for entry in page.entries] == [copy.id]
    assert page.entries[0].outcome == "Set aside as a copy"
    cases = await world.desk.inbox.not_a_copy(TENANT, copy.id)
    assert len(cases) == 1 and cases[0].kind == "records_request"
    assert world.store.faxes[copy.id].copy_cleared
    with pytest.raises(ConflictError):
        await world.desk.inbox.not_a_copy(TENANT, copy.id)


async def test_not_a_copy_from_another_sender_or_after_the_days() -> None:
    world = World()
    await _one_email(world, STAMPED.format(time="10:31"))
    other = await _email(world, STAMPED.format(time="10:40"), sender="5550109999 (x@y.example)")
    assert len(other) == 1
    world.later(days=15)
    later = await _email(world, STAMPED.format(time="10:50"))
    assert len(later) == 1


async def test_a_fax_added_by_hand_is_not_checked_for_a_copy() -> None:
    world = World()
    await world.one(RECORDS)
    assert len(await world.fax(RECORDS)) == 1


# ---- 4. the inbox: cover note, search, filters --------------------------------------------


async def test_the_inbox_searches_and_filters() -> None:
    world = World()
    await world.one(CPAP_FAX)
    await _one_email(world, RECORDS, subject="Fax from Oak Clinic", note="Records for the audit")
    await world.one(JUNK)
    page = await world.desk.inbox.list(TENANT, InboxQuery())
    assert page.kinds["new_order"] == 1
    assert page.kinds["records_request"] == 1
    assert page.kinds["marketing_junk"] == 1
    by_kind = {entry.kind: entry for entry in page.entries}
    assert by_kind["records_request"].outcome == "Sent to Records requests"
    assert by_kind["marketing_junk"].outcome == "Set aside as junk"
    assert by_kind["new_order"].outcome.startswith("Order IN-")
    assert by_kind["records_request"].fax.cover_note == "Records for the audit"

    async def found(**query: str) -> list[str]:
        result = await world.desk.inbox.list(TENANT, InboxQuery(**query))
        return sorted(entry.kind for entry in result.entries)

    assert await found(text="oak clinic") == ["records_request"]
    assert await found(text="audit") == ["records_request"]
    assert await found(text="(555) 010-2000") == ["records_request"]
    assert await found(text="Sampleton") == ["new_order"]
    assert await found(kind="marketing_junk") == ["marketing_junk"]
    assert await found(queue="records_request") == ["records_request"]
    assert await found(status="set_aside") == ["marketing_junk"]
    assert await found(text="nothing like this") == []
    with pytest.raises(ValidationError):
        await found(kind="invoice")


async def test_targets_find_open_orders_and_patients() -> None:
    world = World()
    order_case = await world.one(CPAP_FAX)
    targets = await world.desk.inbox.targets(TENANT, "Sampleton")
    kinds = {target.kind for target in targets}
    assert "patient" in kinds
    assert order_case.patient_id in {target.id for target in targets}
    assert await world.desk.inbox.targets(TENANT, "S") == ()


# ---- 5. settings ------------------------------------------------------------------------


async def test_queue_settings_are_saved_by_an_administrator() -> None:
    world = World()
    with pytest.raises(PermissionDeniedError):
        await world.desk.inbox.save_settings(TENANT, administrator=False, queues=(), copy_days=14)
    agent = await world.desk.inbox.save_settings(
        TENANT,
        administrator=True,
        queues=[InboxQueue("remittance", "  EOBs  ", OWNER)],
        copy_days=7,
    )
    queues = {queue.kind: queue for queue in agent.settings.inbox_queues}
    assert queues["remittance"] == InboxQueue("remittance", "EOBs", OWNER)
    assert queues["records_request"].name == "Records requests"
    assert agent.settings.copy_days == 7
    with pytest.raises(ValidationError):
        await world.desk.inbox.save_settings(TENANT, administrator=True, queues=(), copy_days=0)
    with pytest.raises(ValidationError):
        await world.desk.inbox.save_settings(
            TENANT, administrator=True, queues=[InboxQueue("remittance", " ")], copy_days=7
        )


def test_queue_settings_survive_storage() -> None:
    world = World()
    settings = replace(
        world.store.agents[TENANT].settings,
        inbox_queues=clean_queues([InboxQueue("payer_letter", "Letters", OWNER)]),
        copy_days=30,
    )
    back = settings_from_json(settings_json(settings))
    assert back.inbox_queues == settings.inbox_queues and back.copy_days == 30
    old = settings_json(settings)
    del old["inbox_queues"], old["copy_days"]
    assert settings_from_json(old).inbox_queues == DEFAULT_QUEUES


def test_search_words() -> None:
    assert matches(["Oak Clinic", "5550102000"], "oak 555-010-2000")
    assert not matches(["Oak Clinic"], "elm")
    assert matches(["anything"], "")
