"""Order forms with the records in memory: wording per order type, printing, replacing an
unsigned print, signing on screen, voiding, the order forms check, and the real PDF
printer. All names, numbers and organizations are invented."""

from __future__ import annotations

import hashlib
import io
from datetime import UTC, datetime
from uuid import UUID

import pytest
from PIL import Image
from pypdf import PdfReader

from connect.modules.orders.application.forms import OrderFormService
from connect.modules.orders.application.ports import CheckSources
from connect.modules.orders.application.service import ItemDraft, OrderDraft, OrderService
from connect.modules.orders.domain.checks import ContactState
from connect.modules.orders.domain.forms import (
    Organization,
    Person,
    Sheet,
    SheetLine,
    SheetPolicy,
    SignaturePage,
)
from connect.modules.orders.domain.lists import DEFAULT_LISTS
from connect.modules.orders.infrastructure.form_pdf import PillowFormPrinter
from connect.modules.orders.tests.fakes import (
    FakeContacts,
    FakeFormFacts,
    FakeFormFiles,
    FixedLists,
    MemoryFormStore,
    MemoryOrderStore,
    TextPrinter,
)
from connect.platform.common.errors import ConflictError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
NOW = datetime(2026, 12, 2, 9, tzinfo=UTC)


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGBA", (300, 90), (0, 0, 0, 0)).save(out, format="PNG")
    return out.getvalue()


class Rig:
    def __init__(self) -> None:
        self.store = MemoryOrderStore()
        self.forms_store = MemoryFormStore()
        self.files = FakeFormFiles()
        self.printer = TextPrinter()
        self.forms = OrderFormService(
            self.forms_store,
            self.store,
            FixedLists(DEFAULT_LISTS),
            printer=self.printer,
            files=self.files,
            facts=FakeFormFacts({PERSON: Person(name="Pat Example", birth_date="1950-01-02")}),
            now=lambda: NOW,
        )
        self.service = OrderService(
            self.store,
            FixedLists(DEFAULT_LISTS),
            sources=CheckSources(
                FakeContacts({PERSON: ContactState(active=True, complete=True)}),
                forms=self.forms,
            ),
            now=lambda: NOW,
        )

    async def order(self) -> UUID:
        added = await self.service.add(
            TENANT, USER, OrderDraft(contact_id=PERSON, order_type="CP"), [ItemDraft("E0601")]
        )
        return added.id


async def test_a_form_is_printed_from_the_order_with_the_clients_wording_and_filed() -> None:
    rig = Rig()
    order_id = await rig.order()
    form = await rig.forms.print_form(TENANT, USER, order_id, "aob")
    kind, title, data, active = rig.files.kept[form.document_id]
    assert (kind, title, active) == ("AOB", "Assignment of benefits - ORD-000001", True)
    assert form.printed_sha256 == hashlib.sha256(data).hexdigest()
    sheet = rig.printer.sheets[-1]
    assert sheet.person.name == "Pat Example" and "Example Supply Co" in sheet.wording
    assert [line.code for line in sheet.lines] == ["E0601"]

    await rig.forms.save_template(
        TENANT,
        USER,
        "CP",
        "aob",
        title="Benefits assignment",
        wording="Pay {organization} directly. Call {organization_phone}.",
        required=True,
        signature=True,
        document_kind="",
    )
    with pytest.raises(ValidationError):
        await rig.forms.save_template(
            TENANT,
            USER,
            "ZZ",
            "aob",
            title="",
            wording="",
            required=False,
            signature=True,
            document_kind="",
        )
    with pytest.raises(ValidationError):
        await rig.forms.save_template(
            TENANT,
            USER,
            "",
            "barcode_label",
            title="",
            wording="",
            required=False,
            signature=True,
            document_kind="",
        )
    again = await rig.forms.print_form(TENANT, USER, order_id, "aob")
    assert rig.printer.sheets[-1].wording == "Pay Example Supply Co directly. Call 555-0100."
    # The unsigned print it replaces is void, its document kept but deactivated.
    first = rig.forms_store.forms[form.id]
    assert first.status == "void" and rig.files.kept[form.document_id][3] is False
    assert again.title == "Benefits assignment"

    # A pickup ticket is not for a delivery order.
    with pytest.raises(ValidationError):
        await rig.forms.print_form(TENANT, USER, order_id, "pickup_ticket")


async def test_signing_on_screen_files_a_signed_copy_and_the_check_counts_it() -> None:
    rig = Rig()
    order_id = await rig.order()
    await rig.forms.save_template(
        TENANT,
        USER,
        "",
        "delivery_ticket",
        title="",
        wording="Received.",
        required=True,
        signature=True,
        document_kind="",
    )
    outcome = await rig.service.run_checks(TENANT, order_id)
    forms_check = next(r for r in outcome.results if r.key == "order_forms_present")
    assert forms_check.state == "failed" and "not printed" in forms_check.detail

    form = await rig.forms.print_form(TENANT, USER, order_id, "delivery_ticket")
    outcome = await rig.service.run_checks(TENANT, order_id)
    forms_check = next(r for r in outcome.results if r.key == "order_forms_present")
    assert forms_check.state == "failed" and "not signed" in forms_check.detail

    with pytest.raises(ValidationError):
        await rig.forms.sign(
            TENANT, USER, order_id, form.id, name="P", relation="", drawing=b"", witness=""
        )
    with pytest.raises(ValidationError):
        await rig.forms.sign(
            TENANT,
            USER,
            order_id,
            form.id,
            name="Pat Example",
            relation="",
            drawing=b"not a png",
            witness="",
        )
    signed = await rig.forms.sign(
        TENANT,
        USER,
        order_id,
        form.id,
        name=" Pat  Example ",
        relation="",
        drawing=_png(),
        witness="staff@example.test",
    )
    assert signed.status == "signed" and signed.signer_name == "Pat Example"
    assert signed.signer_relation == "Self" and signed.drawn and signed.witnessed_by == USER
    assert signed.signed_document_id is not None
    kind, _title, data, active = rig.files.kept[signed.signed_document_id]
    assert kind == "CD" and active and b"signed by Pat Example" in data
    assert rig.files.kept[form.document_id][3] is False
    with pytest.raises(ConflictError):
        await rig.forms.sign(
            TENANT,
            USER,
            order_id,
            form.id,
            name="Pat Example",
            relation="",
            drawing=b"",
            witness="",
        )
    outcome = await rig.service.run_checks(TENANT, order_id)
    assert next(r for r in outcome.results if r.key == "order_forms_present").state == "passed"

    # A new print does not replace a signed form; voiding it needs a reason.
    await rig.forms.print_form(TENANT, USER, order_id, "delivery_ticket")
    assert rig.forms_store.forms[form.id].status == "signed"
    with pytest.raises(ValidationError):
        await rig.forms.void(TENANT, USER, order_id, form.id, " ")
    voided = await rig.forms.void(TENANT, USER, order_id, form.id, "Signed the wrong ticket")
    assert voided.status == "void" and rig.files.kept[signed.signed_document_id][3] is False
    needs = await rig.forms.needs(TENANT, order_id)
    ticket = next(n for n in needs if n.template.kind == "delivery_ticket")
    assert ticket.template.required and not ticket.done and len(ticket.forms) == 2


async def test_the_forms_check_blocks_a_move_when_its_setting_says_error() -> None:
    rig = Rig()
    order_id = await rig.order()
    await rig.forms.save_template(
        TENANT,
        USER,
        "CP",
        "consent",
        title="",
        wording="I agree.",
        required=True,
        signature=True,
        document_kind="",
    )
    await rig.service.save_check_settings(
        TENANT, USER, "CP", "done", [("order_forms_present", "error", ())]
    )
    with pytest.raises(ConflictError, match="Consent not printed"):
        await rig.service.move(TENANT, order_id, "done", by=USER)
    form = await rig.forms.print_form(TENANT, USER, order_id, "consent")
    await rig.forms.sign(
        TENANT,
        USER,
        order_id,
        form.id,
        name="Pat Example",
        relation="Spouse",
        drawing=b"",
        witness="",
    )
    moved = await rig.service.move(TENANT, order_id, "done", by=USER)
    assert moved.order.status == "done"


def _sheet(kind: str = "delivery_ticket", lines: int = 3) -> Sheet:
    return Sheet(
        kind=kind,  # pyright: ignore[reportArgumentType]
        title="Delivery ticket",
        organization=Organization("Example Supply Co", "555-0100", ("1 Main St", "Town, ST 00000")),
        order_number="ORD-000042",
        printed_on="2026-12-02",
        person=Person("Pat Example", "1950-01-02", "555-0199", ("2 Side St",)),
        order_date="2026-12-01",
        prescriber="Dr Sample (NPI 1234567890)",
        lines=tuple(
            SheetLine(f"E{index:04d}", 1, 1000, "Rental", ("RR",)) for index in range(lines)
        ),
        policies=(SheetPolicy("Primary", "Example Health", "Gold"),),
        wording="I received the items listed above in good working order.",
    )


def test_the_printer_makes_a_pdf_and_adds_a_signature_page() -> None:
    printer = PillowFormPrinter()
    data = printer.pdf(_sheet())
    assert data.startswith(b"%PDF") and len(PdfReader(io.BytesIO(data)).pages) == 1
    # Many items run to a second page.
    long = printer.pdf(_sheet(lines=80))
    assert len(PdfReader(io.BytesIO(long)).pages) >= 2
    label = printer.pdf(_sheet("barcode_label"))
    page = PdfReader(io.BytesIO(label)).pages[0]
    assert round(float(page.mediabox.width)) == 288  # 4 inches at 72 points an inch
    signed = printer.signed(
        data,
        SignaturePage(
            form_title="Delivery ticket",
            order_number="ORD-000042",
            printed_sha256=hashlib.sha256(data).hexdigest(),
            signer_name="Pat Example",
            signer_relation="Self",
            signed_at=NOW,
            witness="staff@example.test",
            drawing=_png(),
        ),
    )
    assert len(PdfReader(io.BytesIO(signed)).pages) == 2
    with pytest.raises(ValidationError):
        printer.signed(
            data,
            SignaturePage(
                "T", "ORD-1", "x", "Pat Example", "Self", NOW, "w", drawing=b"\x89PNG\r\n\x1a\nbad"
            ),
        )
