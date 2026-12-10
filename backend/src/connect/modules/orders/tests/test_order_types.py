"""Order type setup in memory: the record and sub-types, cloning, default lines and branch
packages on a new order, the allowed diagnoses (warned or refused), templates printed from
an order, messages, outside codes, device settings, the order events and the automatic
moves. All names, codes and numbers are invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.orders.application.order_events import OrderEventFanout
from connect.modules.orders.application.order_types import LineDraft, OrderTypeService
from connect.modules.orders.application.ports import CheckSources
from connect.modules.orders.application.service import ItemDraft, OrderDraft, OrderService
from connect.modules.orders.application.service import LineDraft as MedicalLineDraft
from connect.modules.orders.domain.checks import ContactState
from connect.modules.orders.domain.events import (
    ORDER_CREATED,
    ORDER_STATUS_CHANGED,
    ORDER_TYPE_CHANGED,
)
from connect.modules.orders.domain.lists import DEFAULT_LISTS
from connect.modules.orders.domain.order_types import (
    AiConfig,
    AutoMove,
    DeviceField,
    OrderTypeRecord,
    TypeCode,
    TypePackage,
    TypeSetup,
    check_parent,
    clean_setup,
    clean_values,
    translate,
)
from connect.modules.orders.tests.fakes import FakeContacts, FakeCoverage, MemoryOrderStore
from connect.modules.orders.tests.type_fakes import (
    EditableLists,
    FakeBranches,
    FakeMessenger,
    FakeOutbox,
    FakePeople,
    MemoryFiles,
    MemoryTypeStore,
    TextPaperPrinter,
)
from connect.modules.reference.domain.lists import Option
from connect.platform.common.errors import ConflictError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
BRANCH = UUID("55555555-5555-4555-8555-555555555551")
NOW = datetime(2026, 12, 3, 9, tzinfo=UTC)
PDF = b"%PDF-1.4 sample template"


class Rig:
    def __init__(self) -> None:
        self.store = MemoryTypeStore()
        self.orders_store = MemoryOrderStore()
        self.lists = EditableLists(DEFAULT_LISTS)
        self.files = MemoryFiles()
        self.messenger = FakeMessenger()
        self.outbox = FakeOutbox()
        self.branches = FakeBranches({BRANCH})
        self.types = self._types()
        self.orders = OrderService(
            self.orders_store,
            self.lists,
            sources=CheckSources(
                FakeContacts({PERSON: ContactState(active=True, complete=True)}),
                FakeCoverage(),
                diagnoses=self.types,
            ),
            branches=self.branches,
            events=OrderEventFanout(self.outbox, self.types, now=lambda: NOW),
            now=lambda: NOW,
        )
        self.moving = self._types(moves=self.orders)

    def _types(self, moves: OrderService | None = None) -> OrderTypeService:
        return OrderTypeService(
            self.store,
            self.orders_store,
            self.lists,
            type_list=self.lists,
            branches=self.branches,
            files=self.files,
            printer=TextPaperPrinter(),
            people=FakePeople(),
            messenger=self.messenger,
            moves=moves,
            now=lambda: NOW,
        )

    async def order(self, *codes: str, order_type: str = "CP", branch: UUID | None = None):
        draft = OrderDraft(contact_id=PERSON, order_type=order_type, branch_id=branch)
        return await self.orders.add(TENANT, USER, draft, [ItemDraft(c) for c in codes])


async def test_a_type_record_keeps_its_details_and_sub_types_and_refuses_a_loop() -> None:
    rig = Rig()
    view = await rig.types.save_record(
        TENANT,
        USER,
        OrderTypeRecord(
            TENANT,
            "RCP",
            description="Resupply of CPAP masks and tubing",
            parent_code="CP",
            delivery_type="shipment",
            packages=(TypePackage(900, 300, 200, 150),),
        ),
    )
    assert view.record.parent_code == "CP" and view.record.delivery_type == "shipment"
    cpap = await rig.types.view(TENANT, "CP")
    assert cpap.sub_types == ("RCP",)
    with pytest.raises(ValidationError):
        await rig.types.save_record(TENANT, USER, OrderTypeRecord(TENANT, "CP", parent_code="RCP"))
    with pytest.raises(ValidationError):
        await rig.types.save_record(TENANT, USER, OrderTypeRecord(TENANT, "NOPE"))
    assert check_parent("A", "", {}) is None


async def test_a_new_order_gets_its_type_lines_and_its_branch_package_once() -> None:
    rig = Rig()
    await rig.types.save_lines(
        TENANT,
        USER,
        "CP",
        [
            LineDraft("E0601"),
            LineDraft("A7030", 1),
            LineDraft("A7034", 2, BRANCH),
            LineDraft("A7030", 1, BRANCH),
        ],
    )
    plain = await rig.order("A7030")
    assert [(i.code, i.quantity) for i in plain.items] == [("A7030", 1), ("E0601", 1)]
    branch = await rig.order(branch=BRANCH)
    assert [i.code for i in branch.items] == ["E0601", "A7030", "A7034"]
    other = await rig.order(order_type="MI")
    assert other.items == ()


async def test_cloning_a_type_adds_it_to_the_list_with_its_setup() -> None:
    rig = Rig()
    await rig.types.save_lines(TENANT, USER, "CP", [LineDraft("E0601")])
    await rig.types.save_diagnoses(TENANT, USER, "CP", ["g47.33"])
    await rig.types.save_messages(TENANT, USER, "CP", [("created", "order_confirmation", True)])
    copy = await rig.types.clone(TENANT, USER, "CP", "cp2", "CPAP second site")
    assert copy.code == "CP2" and copy.label == "CPAP second site"
    assert [x.code for x in await rig.types.lines(TENANT, "CP2")] == ["E0601"]
    assert await rig.types.diagnoses(TENANT, "CP2") == ["G47.33"]
    assert [m.template_key for m in await rig.types.messages(TENANT, "CP2")] == [
        "order_confirmation"
    ]
    with pytest.raises(ConflictError):
        await rig.types.clone(TENANT, USER, "CP", "CP2", "Again")


async def test_diagnoses_off_the_type_list_are_warned_or_refused() -> None:
    rig = Rig()
    await rig.types.save_diagnoses(TENANT, USER, "CP", ["G47.33"])
    order = await rig.order("E0601")
    item = order.items[0].id
    # "any": the check has nothing to say.
    outcome = await rig.orders.run_checks(TENANT, order.id)
    allowed = next(r for r in outcome.results if r.key == "diagnoses_allowed")
    await rig.orders.put_medical(TENANT, USER, order.id, [MedicalLineDraft(item, ("J44.9",))], "")
    await rig.types.save_record(TENANT, USER, OrderTypeRecord(TENANT, "CP", diagnosis_rule="warn"))
    outcome = await rig.orders.run_checks(TENANT, order.id)
    allowed = next(r for r in outcome.results if r.key == "diagnoses_allowed")
    assert allowed.state == "failed" and "J44.9" in allowed.detail
    await rig.types.save_record(TENANT, USER, OrderTypeRecord(TENANT, "CP", diagnosis_rule="limit"))
    with pytest.raises(ValidationError, match=r"J44.9"):
        await rig.orders.put_medical(
            TENANT, USER, order.id, [MedicalLineDraft(item, ("J44.9",))], ""
        )
    # A code under an allowed one (its prefix) is allowed.
    await rig.orders.put_medical(TENANT, USER, order.id, [MedicalLineDraft(item, ("G47.33",))], "")


async def test_a_template_is_kept_and_printed_with_a_cover_for_an_order() -> None:
    rig = Rig()
    with pytest.raises(ValidationError):
        await rig.types.add_template(TENANT, USER, "CP", title="Setup", data=b"not a pdf")
    template = await rig.types.add_template(TENANT, USER, "CP", title="Setup sheet", data=PDF)
    order = await rig.order("E0601")
    assert [t.id for t in await rig.types.order_templates(TENANT, order.id)] == [template.id]
    document = await rig.types.print_template(TENANT, USER, order.id, template.id)
    owner, owner_id, kind, data = rig.files.kept[document]
    assert (owner, owner_id, kind) == ("order", order.id, "OFRM")
    assert data.startswith(b"COVER Setup sheet") and data.endswith(PDF)
    await rig.types.set_template_active(TENANT, template.id, False)
    assert await rig.types.order_templates(TENANT, order.id) == []


async def test_order_events_go_to_the_outbox_and_messages_are_sent_by_choice() -> None:
    rig = Rig()
    await rig.types.save_messages(
        TENANT,
        USER,
        "CP",
        [("created", "order_confirmation", True), ("on_hold", "order_on_hold", False)],
    )
    with pytest.raises(ValidationError):
        await rig.types.save_messages(TENANT, USER, "CP", [("done", "made_up", False)])
    order = await rig.order("E0601")
    await rig.orders.change(TENANT, USER, order.id, OrderDraft(contact_id=PERSON, order_type="MI"))
    await rig.orders.move(TENANT, order.id, "on_hold", by=USER, reason="Waiting on the doctor")
    assert [e for e, _ in rig.outbox.events] == [
        ORDER_CREATED,
        ORDER_TYPE_CHANGED,
        ORDER_STATUS_CHANGED,
    ]
    payload = rig.outbox.events[2][1]
    assert payload["from_status"] == "open" and payload["to_status"] == "on_hold"
    assert "contact_id" not in payload
    # The automatic one is sent by the outbox worker; a person sends the other.
    made = await rig.orders_store.get(TENANT, order.id)
    assert made is not None
    assert await rig.types.send_automatic(made, "on_hold") is False
    first = await rig.order("E0601")
    assert await rig.types.send_automatic(first, "created", key="event-1") is True
    assert rig.messenger.sent == [(first.id, "order_confirmation", "created", "event-1")]


async def test_outside_codes_translate_to_the_client_type() -> None:
    rig = Rig()
    await rig.types.save_codes(TENANT, USER, "CP", [("Partner feed", "PAP-NEW")])
    assert await rig.types.translate(TENANT, "pap-new") == "CP"
    assert await rig.types.translate(TENANT, "MI") == "MI"
    assert await rig.types.outside_code(TENANT, "CP", "partner feed") == "PAP-NEW"
    both = [
        TypeCode(TENANT, "A", "X", "CP"),
        TypeCode(TENANT, "B", "X", "MI"),
    ]
    assert translate(both, "X", ["CP", "MI"]) == "X"


async def test_device_settings_are_kept_per_order_by_the_type_fields() -> None:
    rig = Rig()
    pressure = DeviceField(uuid4(), TENANT, "CP", "pressure", "Pressure", "number", "cm H2O")
    humid = DeviceField(uuid4(), TENANT, "CP", "humidifier", "Humidifier", "yes_no")
    await rig.types.save_fields(TENANT, USER, "CP", [pressure, humid])
    order = await rig.order("E0601")
    saved = await rig.types.save_device(
        TENANT, USER, order.id, {"pressure": "10", "humidifier": "yes"}
    )
    assert dict(saved.values.values) == {"pressure": "10", "humidifier": "yes"}
    with pytest.raises(ValidationError):
        clean_values([pressure], {"pressure": "ten"})
    await rig.types.save_fields(TENANT, USER, "CP", [pressure])
    shown = await rig.types.device(TENANT, order.id)
    assert [(f.key, f.active) for f in shown.fields] == [
        ("pressure", True),
        ("humidifier", False),
    ]


async def test_an_automatic_move_runs_through_the_order_move_once_its_checks_pass() -> None:
    rig = Rig()
    with pytest.raises(ValidationError):
        await rig.types.save_auto_move(TENANT, USER, AutoMove(uuid4(), TENANT, "open", "done", ()))
    with pytest.raises(ValidationError):
        await rig.types.save_auto_move(
            TENANT, USER, AutoMove(uuid4(), TENANT, "open", "done", ("made_up",))
        )
    await rig.types.save_auto_move(
        TENANT,
        USER,
        AutoMove(uuid4(), TENANT, "open", "on_hold", ("prescriber_present",), "CP", "No doctor"),
    )
    waiting = await rig.order("E0601")
    other = await rig.order("E0601", order_type="MI")
    await rig.orders.change(
        TENANT,
        USER,
        waiting.id,
        OrderDraft(contact_id=PERSON, order_type="CP", prescriber_name="Dr Sample"),
    )
    run = await rig.moving.run_auto_moves(TENANT)
    assert run.moved == 1
    moved = await rig.orders_store.get(TENANT, waiting.id)
    untouched = await rig.orders_store.get(TENANT, other.id)
    assert moved is not None and moved.status == "on_hold"
    assert untouched is not None and untouched.status == "open"
    history = await rig.orders_store.moves(TENANT, waiting.id)
    assert history[-1].reason.startswith("Automatic move")


async def test_the_old_screen_setup_is_kept_checked_and_cloned() -> None:
    rig = Rig()
    rig.lists.lists = [
        replace(d, options=(Option("RUSH", "Rush"),)) if d.key == "order_tag" else d
        for d in rig.lists.lists
    ]
    assert await rig.types.setup(TENANT, "CP") == TypeSetup()
    config = AiConfig(uuid4(), "CPAP qualification", minimum_percent=80)
    saved = await rig.types.save_setup(
        TENANT,
        USER,
        "CP",
        TypeSetup(
            tags=("RUSH", "RUSH"),
            legacy_id=" 12 ",
            skip_insurance_claim=True,
            appointment_minutes=45,
            declared_value_cents=25000,
            compliance_days=90,
            ai_configs=(config,),
        ),
    )
    assert saved.tags == ("RUSH",) and saved.legacy_id == "12"
    assert saved.ai_configs[0].created_by == USER and saved.ai_configs[0].created_at == NOW
    assert (await rig.types.setup(TENANT, "CP")).compliance_days == 90
    with pytest.raises(ValidationError):
        await rig.types.save_setup(TENANT, USER, "CP", TypeSetup(tags=("NOPE",)))
    with pytest.raises(ValidationError):
        await rig.types.save_setup(TENANT, USER, "CP", TypeSetup(appointment_minutes=2))
    with pytest.raises(ValidationError):
        clean_setup(TypeSetup(ai_configs=(replace(config, rule_url="ftp://x"),)))
    copy = await rig.types.clone(TENANT, USER, "CP", "CP3", "CPAP third")
    cloned = await rig.types.setup(TENANT, copy.code)
    assert cloned.skip_insurance_claim and cloned.legacy_id == ""


async def test_line_details_and_required_device_settings() -> None:
    rig = Rig()
    lines = await rig.types.save_lines(
        TENANT,
        USER,
        "CP",
        [LineDraft("E0601", setup_minutes=30, main=True, vendor_product_id="V-1")],
    )
    assert lines[0].setup_minutes == 30 and lines[0].main and lines[0].vendor_product_id == "V-1"
    with pytest.raises(ValidationError):
        await rig.types.save_lines(
            TENANT, USER, "CP", [LineDraft("E0601", main=True), LineDraft("A7030", main=True)]
        )
    pressure = DeviceField(
        uuid4(),
        TENANT,
        "CP",
        "pressure",
        "Pressure",
        "number",
        default_value="10",
        required_on_save=True,
    )
    await rig.types.save_fields(TENANT, USER, "CP", [pressure])
    order = await rig.order("E0601")
    with pytest.raises(ValidationError):
        await rig.types.save_device(TENANT, USER, order.id, {"pressure": ""})
    with pytest.raises(ValidationError):
        await rig.types.save_fields(TENANT, USER, "CP", [replace(pressure, default_value="high")])
