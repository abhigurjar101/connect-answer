"""CMN tools in memory: one paper used by several orders of a contact (conjoined, unlinked,
moved to the paper that replaces it), question sets with their answers and printed CMN,
and prescription drafts printed and opened in the e-prescribing screen. All names, codes
and numbers are invented."""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from connect.modules.orders.application.cmn import CmnPaperLinks, CmnService
from connect.modules.orders.application.paperwork import PaperworkService
from connect.modules.orders.application.ports import CheckSources
from connect.modules.orders.application.service import ItemDraft, OrderDraft, OrderService
from connect.modules.orders.domain.checks import ContactState
from connect.modules.orders.domain.cmn import Question, QuestionSet, RxBody, RxLine
from connect.modules.orders.domain.lists import DEFAULT_LISTS
from connect.modules.orders.tests.fakes import (
    FakeContacts,
    FakeCoverage,
    FakeDocumentsKnown,
    FixedLists,
    MemoryOrderStore,
    MemoryPaperworkStore,
)
from connect.modules.orders.tests.type_fakes import (
    FakePeople,
    FakePrescribing,
    MemoryCmnStore,
    MemoryFiles,
    TextPaperPrinter,
)
from connect.platform.common.errors import (
    ConflictError,
    ServiceUnavailableError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
OTHER_PERSON = UUID("66666666-6666-4666-8666-666666666662")
DOCUMENT = UUID("77777777-7777-4777-8777-777777777771")
NOW = datetime(2026, 12, 3, 9, tzinfo=UTC)


class Rig:
    def __init__(self, *, prescribing: FakePrescribing | None = None) -> None:
        self.store = MemoryOrderStore()
        self.papers = MemoryPaperworkStore(self.store)
        self.cmn_store = MemoryCmnStore()
        self.files = MemoryFiles()
        self.prescribing = prescribing or FakePrescribing()
        contacts = FakeContacts(
            {
                PERSON: ContactState(active=True, complete=True),
                OTHER_PERSON: ContactState(active=True, complete=True),
            }
        )
        self.paperwork = PaperworkService(
            self.papers,
            self.store,
            FixedLists(DEFAULT_LISTS),
            documents=FakeDocumentsKnown({DOCUMENT}),
            links=CmnPaperLinks(self.cmn_store, self.papers),
            now=lambda: NOW,
        )
        self.orders = OrderService(
            self.store,
            FixedLists(DEFAULT_LISTS),
            sources=CheckSources(contacts, FakeCoverage(), paperwork=self.paperwork),
            now=lambda: NOW,
        )
        self.cmn = CmnService(
            self.cmn_store,
            self.papers,
            self.store,
            self.paperwork,
            contacts=contacts,
            people=FakePeople(),
            printer=TextPaperPrinter(),
            files=self.files,
            prescribing=self.prescribing,
            now=lambda: NOW,
        )

    async def order(self, *codes: str, person: UUID = PERSON) -> UUID:
        draft = OrderDraft(contact_id=person, order_type="CP", prescriber_name="Dr Sample")
        added = await self.orders.add(TENANT, USER, draft, [ItemDraft(c) for c in codes])
        return added.id

    async def signed_cmn(self, order_id: UUID) -> UUID:
        paper = await self.paperwork.add(TENANT, USER, order_id, "CMN")
        await self.paperwork.receive(TENANT, order_id, paper.id, DOCUMENT, by=USER)
        await self.paperwork.sign(
            TENANT, order_id, paper.id, signed_on=date(2026, 11, 20), length_of_need=12, by=USER
        )
        return paper.id


async def test_a_paper_is_shared_with_another_order_and_follows_its_replacement() -> None:
    rig = Rig()
    await rig.paperwork.save_settings(
        TENANT,
        USER,
        by_type={"CP": ["CMN"]},
        by_item={},
        signed_window_days=90,
        reask_limit=2,
        reask_days=3,
    )
    first = await rig.order("E0601")
    second = await rig.order("A7030")
    stranger = await rig.order("A7030", person=OTHER_PERSON)
    paper = await rig.signed_cmn(first)
    assert await rig.paperwork.missing(await _get(rig, second), NOW.date()) == ("CMN",)
    with pytest.raises(ValidationError):
        await rig.cmn.conjoin(TENANT, USER, first, paper, stranger)
    link = await rig.cmn.conjoin(TENANT, USER, first, paper, second)
    with pytest.raises(ConflictError):
        await rig.cmn.conjoin(TENANT, USER, first, paper, second)
    assert await rig.paperwork.missing(await _get(rig, second), NOW.date()) == ()
    linked = await rig.cmn.linked_into(TENANT, second)
    assert [(x.paper.id, x.from_number) for x in linked] == [
        (paper, (await _get(rig, first)).number)
    ]
    # Recertifying moves the link to the new paper.
    renewed = await rig.paperwork.recertify(TENANT, first, paper, by=USER)
    links = await rig.cmn.links_of_paper(TENANT, first, renewed.id)
    assert [x.order_id for x, _ in links if x.live] == [second]
    with pytest.raises(ConflictError):
        await rig.cmn.conjoin(TENANT, USER, first, paper, second)
    # Unlinking keeps the row as history.
    live = next(x for x, _ in links if x.live)
    await rig.cmn.unlink(TENANT, USER, first, renewed.id, live.id)
    after = await rig.cmn.links_of_paper(TENANT, first, renewed.id)
    assert [(x.id, x.live) for x, _ in after] == [(link.id, False)]
    assert await rig.cmn.links_of_paper(TENANT, first, paper) == []


async def _get(rig: Rig, order_id: UUID):
    found = await rig.store.get(TENANT, order_id)
    assert found is not None
    return found


async def test_question_set_answers_are_kept_and_printed_as_a_cmn() -> None:
    rig = Rig()
    order_id = await rig.order("E1390")
    paper = await rig.signed_cmn(order_id)
    sets = await rig.cmn.question_sets(TENANT)
    assert {"oxygen_cmn", "infusion_dif", "cpap_guide"} <= {s.key for s in sets}
    with pytest.raises(ValidationError):
        await rig.cmn.save_question_set(
            TENANT, USER, QuestionSet("oxygen_cmn", "Mine", (Question("a", "A?"),))
        )
    own = await rig.cmn.save_question_set(
        TENANT,
        USER,
        QuestionSet("walker_guide", "Walker guide", (Question("height", "Height in inches"),)),
    )
    assert own.key == "walker_guide"
    with pytest.raises(ValidationError):
        await rig.cmn.put_answers(TENANT, USER, order_id, paper, "cpap_guide", {"nope": "x"})
    found = await rig.cmn.put_answers(
        TENANT, USER, order_id, paper, "cpap_guide", {"pressure": "10", "mask": "Nasal, medium"}
    )
    assert found.question_set is not None and found.question_set.key == "cpap_guide"
    assert found.answers == {"pressure": "10", "mask": "Nasal, medium"}
    document = await rig.cmn.print_paper(TENANT, USER, order_id, paper)
    owner, owner_id, kind, data = rig.files.kept[document]
    assert (owner, owner_id, kind) == ("order", order_id, "CMN")
    assert b"Pressure prescribed (cm H2O) = 10" in data


async def test_a_prescription_draft_is_printed_opened_and_closed_by_a_person() -> None:
    rig = Rig()
    order_id = await rig.order("E0601")
    body = RxBody(lines=(RxLine("CPAP device", "Nightly", "1"),), diagnoses=("G47.33",))
    with pytest.raises(ValidationError):
        await rig.cmn.add_draft(TENANT, USER, contact_id=OTHER_PERSON, order_id=order_id, body=body)
    draft = await rig.cmn.add_draft(TENANT, USER, contact_id=PERSON, order_id=order_id, body=body)
    assert draft.prescriber_name == "Dr Sample" and draft.status == "draft"
    printed = await rig.cmn.print_draft(TENANT, USER, draft.id)
    assert printed.document_id is not None
    assert rig.files.kept[printed.document_id][:3] == ("order", order_id, "OFRM")
    opened, screen = await rig.cmn.open_prescribing(TENANT, USER, draft.id)
    assert screen.url and opened.handed_at == NOW
    assert rig.prescribing.asked == [(PERSON, ("CPAP device",))]
    with pytest.raises(ValidationError):
        await rig.cmn.close_draft(TENANT, USER, draft.id, "cancelled")
    done = await rig.cmn.close_draft(TENANT, USER, draft.id, "prescribed", note="Signed")
    assert done.status == "prescribed"
    with pytest.raises(ConflictError):
        await rig.cmn.change_draft(
            TENANT,
            USER,
            draft.id,
            body=body,
            prescriber_id=None,
            prescriber_name="",
            prescriber_npi="",
        )
    assert [d.id for d in await rig.cmn.drafts(TENANT, contact_id=PERSON)] == [draft.id]


async def test_prescribing_that_is_not_set_up_says_so() -> None:
    rig = Rig(prescribing=FakePrescribing(configured=False))
    order_id = await rig.order("E0601")
    draft = await rig.cmn.add_draft(
        TENANT,
        USER,
        contact_id=PERSON,
        order_id=order_id,
        body=RxBody(lines=(RxLine("CPAP device"),)),
    )
    with pytest.raises(ServiceUnavailableError):
        await rig.cmn.open_prescribing(TENANT, USER, draft.id)
