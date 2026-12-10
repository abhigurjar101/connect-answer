"""Order type setup: the type's record, its default lines and branch packages, allowed
diagnoses, template PDFs, shipping package defaults, messages, outside codes, device
settings and automatic status moves; cloning a type; and what an order uses of its type
(default lines when it is made, its device setting values, printing a template, sending its
type's message, the automatic moves).

Changing a type's setup needs `orders.types.change`; the route decides. A type is a code of
the client's `order_type` list; cloning adds the new code to that list.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol
from uuid import UUID, uuid4

import structlog

from connect.modules.orders.application.ports import (
    ApprovalSetup,
    Branches,
    ListSource,
    MoveOrigin,
    OrderFilter,
    OrderStore,
    Savepoints,
)
from connect.modules.orders.application.type_ports import (
    OrderMessenger,
    OrderTypeStore,
    PaperPrinter,
    People,
    ProductCatalog,
    TypeFiles,
    TypeVersionStore,
)
from connect.modules.orders.domain.checks import REGISTRY, Outcome
from connect.modules.orders.domain.order_types import (
    MAX_CODES,
    MAX_DIAGNOSES,
    MAX_FIELDS,
    MAX_LINES,
    MAX_TEMPLATE_BYTES,
    MAX_TEMPLATES,
    AiConfig,
    AutoMove,
    DefaultLine,
    DeviceField,
    DeviceValues,
    DiagnosisRule,
    MessageEvent,
    OrderTypeRecord,
    TypeCode,
    TypeMessage,
    TypeSetup,
    TypeTemplate,
    check_main_lines,
    check_parent,
    clean_auto_move,
    clean_field,
    clean_line,
    clean_outside_code,
    clean_record,
    clean_setup,
    clean_system,
    clean_values,
    lines_for,
    moves_for,
    translate,
)
from connect.modules.orders.domain.orders import (
    Order,
    OrderStatus,
    check_items,
    clean_item,
    clean_text,
)
from connect.modules.orders.domain.type_versions import (
    TypeLinks,
    TypeVersion,
    changed_sections,
    clean_capabilities,
    clean_note,
    clean_products,
    plain,
)
from connect.modules.reference.domain.icd import bare, dotted, is_code
from connect.modules.reference.domain.lists import ListDef, Option, allows
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.time import utcnow

log = structlog.get_logger()

TYPE_LIST = "order_type"
TEMPLATE_OWNER = "order_type_template"
"""How documents name the record a type's template PDF belongs to: the template itself."""
ORDER_OWNER = "order"
AUTO_MOVE_LIMIT = 500
"""Orders looked at per automatic move in one run, at most."""


class TypeListWriter(Protocol):
    """Adds a code to the client's `order_type` list (kept by `reference`)."""

    async def add_option(self, tenant_id: UUID, code: str, label: str) -> None: ...


class OrderMoves(Protocol):
    """Orders' own checks and move: `OrderService`."""

    async def run_checks(
        self, tenant_id: UUID, order_id: UUID, *, status: OrderStatus | None = None
    ) -> Outcome: ...

    async def move(
        self,
        tenant_id: UUID,
        order_id: UUID,
        to: OrderStatus,
        *,
        by: UUID | None = None,
        by_module: str = "",
        reason: str = "",
        run_checks: bool = True,
        origin: MoveOrigin | None = None,
        expected: OrderStatus | None = None,
    ) -> object: ...


@dataclass(frozen=True, slots=True)
class TypeView:
    """One order type: its code and name from the list, and its record."""

    code: str
    label: str
    active: bool
    record: OrderTypeRecord
    approval_required: bool
    sub_types: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class LineDraft:
    code: str
    quantity: int = 1
    branch_id: UUID | None = None
    price_type: str = ""
    modifiers: tuple[str, ...] = ()
    setup_minutes: int | None = None
    pickup_minutes: int | None = None
    exchange_minutes: int | None = None
    vendor_product_id: str = ""
    main: bool = False
    paper_default: bool = False


@dataclass(frozen=True, slots=True)
class DeviceView:
    """The device settings of an order: its type's fields and the values kept."""

    fields: tuple[DeviceField, ...]
    values: DeviceValues


@dataclass(frozen=True, slots=True)
class AutoMoveRun:
    looked_at: int
    moved: int


def _options(lists: Sequence[ListDef]) -> tuple[Option, ...]:
    found = next((d for d in lists if d.key == TYPE_LIST and d.owner == "orders"), None)
    if found is None:
        found = next((d for d in lists if d.key == TYPE_LIST), None)
    return found.options if found is not None else ()


def _is_pdf(data: bytes) -> bool:
    return data[:5] == b"%PDF-"


def _changed(before: AiConfig | None, after: AiConfig) -> bool:
    if before is None:
        return True
    return (before.name, before.kind, before.minimum_percent, before.rule_url, before.active) != (
        after.name,
        after.kind,
        after.minimum_percent,
        after.rule_url,
        after.active,
    )


class OrderTypeService:
    def __init__(
        self,
        store: OrderTypeStore,
        orders: OrderStore,
        lists: ListSource,
        *,
        approvals: ApprovalSetup | None = None,
        branches: Branches | None = None,
        type_list: TypeListWriter | None = None,
        files: TypeFiles | None = None,
        printer: PaperPrinter | None = None,
        people: People | None = None,
        messenger: OrderMessenger | None = None,
        moves: OrderMoves | None = None,
        savepoints: Savepoints | None = None,
        versions: TypeVersionStore | None = None,
        products: ProductCatalog | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        # The version history and links of each type (t_0107). None: no versions are kept.
        self._versions = versions
        self._products = products
        self._orders = orders
        self._lists = lists
        self._approvals = approvals
        self._branches = branches
        self._type_list = type_list
        self._files = files
        self._printer = printer
        self._people = people
        self._messenger = messenger
        self._moves = moves
        self._savepoints = savepoints
        self._now = now
        self._new_id = new_id

    # ---- the types ------------------------------------------------------------------------

    async def _known(self, tenant_id: UUID, code: str) -> str:
        cleaned = code.strip()
        if not cleaned or not allows(await self._lists.current(tenant_id), TYPE_LIST, cleaned):
            raise ValidationError("choose the order type from the list")
        return cleaned

    async def types(self, tenant_id: UUID) -> list[TypeView]:
        """Every order type of the list, with its record, by position then name."""
        options = _options(await self._lists.current(tenant_id))
        records = {r.code: r for r in await self._store.records(tenant_id)}
        approval = (
            await self._approvals.approval_types(tenant_id) if self._approvals else frozenset()
        )
        views = [
            TypeView(
                code=o.code,
                label=o.label,
                active=o.active,
                record=records.get(o.code) or OrderTypeRecord(tenant_id=tenant_id, code=o.code),
                approval_required=o.code in approval,
                sub_types=tuple(r.code for r in records.values() if r.parent_code == o.code),
            )
            for o in options
        ]
        return sorted(views, key=lambda v: (v.record.position, v.label.casefold()))

    async def view(self, tenant_id: UUID, code: str) -> TypeView:
        found = next((v for v in await self.types(tenant_id) if v.code == code), None)
        if found is None:
            raise NotFoundError("that order type is not in your list")
        return found

    async def record(self, tenant_id: UUID, code: str) -> OrderTypeRecord:
        return await self._store.record(tenant_id, code) or OrderTypeRecord(tenant_id, code)

    async def save_record(
        self,
        tenant_id: UUID,
        by: UUID,
        record: OrderTypeRecord,
        *,
        approval_required: bool | None = None,
    ) -> TypeView:
        code = await self._known(tenant_id, record.code)
        if record.parent_code.strip():
            await self._known(tenant_id, record.parent_code)
        parents = {r.code: r.parent_code for r in await self._store.records(tenant_id)}
        check_parent(code, record.parent_code.strip(), parents)
        cleaned = clean_record(
            replace(record, code=code, tenant_id=tenant_id, updated_at=self._now(), updated_by=by)
        )
        await self._store.save_record(cleaned)
        if approval_required is not None and self._approvals is not None:
            await self._approvals.save_approval(
                tenant_id, code, approval_required, by=by, at=self._now()
            )
        await self._capture(tenant_id, by, code)
        return await self.view(tenant_id, code)

    async def clone(
        self, tenant_id: UUID, by: UUID, source: str, new_code: str, label: str
    ) -> TypeView:
        """A new order type with the setup of another: its record, default lines, allowed
        diagnoses, templates, messages, device settings and approval. The new code is added
        to the client's list. Outside codes are not copied: each names one type."""
        code = await self._known(tenant_id, source)
        target = "".join(new_code.split()).upper()
        name = clean_text(label, 80)
        if not target or len(target) > 20 or not name:
            raise ValidationError("give the new type a code of up to 20 characters and a name")
        options = _options(await self._lists.current(tenant_id))
        if any(o.code.upper() == target for o in options):
            raise ConflictError("that code is already an order type")
        if self._type_list is None:
            raise ServiceUnavailableError("the order type list cannot be changed here")
        await self._type_list.add_option(tenant_id, target, name)
        now = self._now()
        found = await self.record(tenant_id, code)
        await self._store.save_record(
            replace(
                found, code=target, parent_code=found.parent_code, updated_at=now, updated_by=by
            )
        )
        await self._store.replace_lines(
            tenant_id,
            target,
            [
                replace(line, id=self._new_id(), order_type=target, created_at=now, created_by=by)
                for line in await self._store.lines(tenant_id, code)
            ],
        )
        await self._store.replace_diagnoses(
            tenant_id, target, await self._store.diagnoses(tenant_id, code)
        )
        for template in await self._store.templates(tenant_id, code):
            await self._store.save_template(
                replace(
                    template, id=self._new_id(), order_type=target, created_at=now, created_by=by
                )
            )
        await self._store.replace_messages(
            tenant_id,
            target,
            [
                replace(m, order_type=target, updated_at=now, updated_by=by)
                for m in await self._store.messages(tenant_id, code)
            ],
        )
        await self._store.replace_fields(
            tenant_id,
            target,
            [
                replace(f, id=self._new_id(), order_type=target, updated_at=now, updated_by=by)
                for f in await self._store.fields(tenant_id, code)
            ],
        )
        setup = await self._store.setup(tenant_id, code)
        if setup is not None:
            await self._store.save_setup(
                tenant_id, target, replace(setup, legacy_id="", updated_at=now, updated_by=by)
            )
        if self._approvals is not None and code in await self._approvals.approval_types(tenant_id):
            await self._approvals.save_approval(tenant_id, target, True, by=by, at=now)
        settings = [s for s in await self._orders.check_settings(tenant_id) if s.order_type == code]
        for setting in settings:
            await self._orders.save_check_settings(
                replace(setting, order_type=target, updated_at=now, updated_by=by)
            )
        await self._capture(tenant_id, by, target, note=f"Cloned from {code}")
        return await self.view(tenant_id, target)

    # ---- version history and links (t_0107) ------------------------------------------------

    def _version_store(self) -> TypeVersionStore:
        if self._versions is None:
            raise ServiceUnavailableError("order type versions are not kept here")
        return self._versions

    async def snapshot(self, tenant_id: UUID, code: str) -> dict[str, object]:
        """The whole setup of a type as one version keeps it."""
        record = await self._store.record(tenant_id, code)
        setup = await self._store.setup(tenant_id, code)
        links = await self._versions.links(tenant_id, code) if self._versions else None
        return {
            "record": plain(record) if record is not None else None,
            "setup": plain(setup) if setup is not None else None,
            "lines": plain(
                sorted(
                    await self._store.lines(tenant_id, code),
                    key=lambda x: (str(x.branch_id or ""), x.position),
                )
            ),
            "diagnoses": sorted(await self._store.diagnoses(tenant_id, code)),
            "messages": plain(
                sorted(await self._store.messages(tenant_id, code), key=lambda m: m.event)
            ),
            "fields": plain(
                sorted(await self._store.fields(tenant_id, code), key=lambda f: f.position)
            ),
            "links": {
                "capabilities": list(links.capabilities) if links else [],
                "product_ids": [str(p) for p in links.product_ids] if links else [],
            },
        }

    async def _capture(self, tenant_id: UUID, by: UUID | None, code: str, note: str = "") -> None:
        """Keep a new version when the setup changed. Nothing when no versions are kept."""
        if self._versions is None:
            return
        snapshot = await self.snapshot(tenant_id, code)
        latest = await self._versions.latest_version(tenant_id, code)
        changed = changed_sections(latest.snapshot if latest else None, snapshot)
        if latest is not None and not changed:
            return
        await self._versions.add_version(
            TypeVersion(
                id=self._new_id(),
                tenant_id=tenant_id,
                order_type=code,
                version=(latest.version if latest else 0) + 1,
                at=self._now(),
                by=by,
                changed=changed,
                snapshot=snapshot,
                note=clean_note(note),
            )
        )

    async def type_versions(self, tenant_id: UUID, order_type: str) -> list[TypeVersion]:
        """The type's versions, newest first."""
        code = await self._known(tenant_id, order_type)
        return await self._version_store().versions(tenant_id, code)

    async def type_version(self, tenant_id: UUID, order_type: str, number: int) -> TypeVersion:
        code = await self._known(tenant_id, order_type)
        found = await self._version_store().version(tenant_id, code, number)
        if found is None:
            raise NotFoundError("that version of the order type is not kept")
        return found

    async def links(self, tenant_id: UUID, order_type: str) -> TypeLinks:
        code = await self._known(tenant_id, order_type)
        return await self._version_store().links(tenant_id, code) or TypeLinks(tenant_id, code)

    async def save_links(
        self,
        tenant_id: UUID,
        by: UUID,
        order_type: str,
        *,
        capabilities: Sequence[str],
        product_ids: Sequence[UUID],
    ) -> TypeLinks:
        """The AI employee capabilities that work the type's orders and the inventory
        products it uses. Each product must be one of the organization's items."""
        code = await self._known(tenant_id, order_type)
        store = self._version_store()
        products = clean_products(product_ids)
        if products:
            if self._products is None:
                raise ServiceUnavailableError("inventory products cannot be read here")
            known = await self._products.known(tenant_id, products)
            if any(p not in known for p in products):
                raise ValidationError("link only your own inventory items")
        links = TypeLinks(
            tenant_id=tenant_id,
            order_type=code,
            capabilities=clean_capabilities(capabilities),
            product_ids=products,
            updated_at=self._now(),
            updated_by=by,
        )
        await store.save_links(links)
        await self._capture(tenant_id, by, code)
        return links

    # ---- the old screen's setup --------------------------------------------------------------

    async def setup(self, tenant_id: UUID, code: str) -> TypeSetup:
        known = await self._known(tenant_id, code)
        return await self._store.setup(tenant_id, known) or TypeSetup()

    async def save_setup(self, tenant_id: UUID, by: UUID, code: str, setup: TypeSetup) -> TypeSetup:
        """Tags, legacy id, billing and claim switches, resupply, appointment length,
        declared value, integrations, bucket, compliance days and AI configs. Tags and the
        bucket type come from their lists; an AI config keeps who added it and when."""
        known = await self._known(tenant_id, code)
        lists = await self._lists.current(tenant_id)
        cleaned = clean_setup(setup)
        for tag in cleaned.tags:
            if not allows(lists, "order_tag", tag):
                raise ValidationError("choose the tags from the list")
        if cleaned.bucket_type and not allows(lists, "order_bucket_type", cleaned.bucket_type):
            raise ValidationError("choose the bucket type from the list")
        now = self._now()
        before = {c.id: c for c in (await self.setup(tenant_id, known)).ai_configs}
        configs = tuple(
            replace(
                c,
                created_at=before[c.id].created_at if c.id in before else now,
                created_by=before[c.id].created_by if c.id in before else by,
                updated_at=now if _changed(before.get(c.id), c) else before[c.id].updated_at,
            )
            for c in cleaned.ai_configs
        )
        kept = replace(cleaned, ai_configs=configs, updated_at=now, updated_by=by)
        await self._store.save_setup(tenant_id, known, kept)
        await self._capture(tenant_id, by, known)
        return kept

    # ---- default lines and branch packages ---------------------------------------------------

    async def lines(self, tenant_id: UUID, order_type: str) -> list[DefaultLine]:
        code = await self._known(tenant_id, order_type)
        return sorted(
            await self._store.lines(tenant_id, code),
            key=lambda x: (x.branch_id is not None, str(x.branch_id or ""), x.position),
        )

    async def save_lines(
        self, tenant_id: UUID, by: UUID, order_type: str, drafts: Sequence[LineDraft]
    ) -> list[DefaultLine]:
        """Replace the type's default lines: those for every branch and each branch's
        package. A code is once per branch."""
        code = await self._known(tenant_id, order_type)
        if len(drafts) > MAX_LINES:
            raise ValidationError(f"a type has at most {MAX_LINES} default lines")
        lists = await self._lists.current(tenant_id)
        now = self._now()
        lines: list[DefaultLine] = []
        seen: set[tuple[UUID | None, str]] = set()
        for position, draft in enumerate(drafts):
            if draft.branch_id is not None and (
                self._branches is None
                or not await self._branches.exists(tenant_id, draft.branch_id)
            ):
                raise ValidationError("that branch is not one of your branches")
            if draft.price_type.strip() and not allows(
                lists, "price_type", draft.price_type.strip()
            ):
                raise ValidationError(f"choose rental or purchase for {draft.code} from the list")
            line = clean_line(
                DefaultLine(
                    id=self._new_id(),
                    tenant_id=tenant_id,
                    order_type=code,
                    code=draft.code,
                    quantity=draft.quantity,
                    branch_id=draft.branch_id,
                    position=position,
                    price_type=draft.price_type,
                    modifiers=draft.modifiers,
                    created_at=now,
                    created_by=by,
                    setup_minutes=draft.setup_minutes,
                    pickup_minutes=draft.pickup_minutes,
                    exchange_minutes=draft.exchange_minutes,
                    vendor_product_id=draft.vendor_product_id,
                    main=draft.main,
                    paper_default=draft.paper_default,
                )
            )
            if (line.branch_id, line.code) in seen:
                raise ValidationError(f"{line.code} is given twice for the same branch")
            seen.add((line.branch_id, line.code))
            lines.append(line)
        check_main_lines(lines)
        await self._store.replace_lines(tenant_id, code, lines)
        await self._capture(tenant_id, by, code)
        return await self.lines(tenant_id, code)

    async def add_default_lines(self, order: Order, *, by: UUID | None) -> int:
        """Give a new order its type's default lines (and its branch's package), each code
        not already on it. Only an order a person made on its own: not Intake's, a loaded
        one, nor a copy, split, pickup or exchange. Returns how many were added."""
        if order.source != "person" or order.made_from or not order.order_type:
            return 0
        wanted = lines_for(
            await self._store.lines(order.tenant_id, order.order_type),
            order.order_type,
            order.branch_id,
            [item.code for item in order.items],
        )
        if not wanted:
            return 0
        found = await self._orders.lock(order.tenant_id, order.id)
        if found is None:
            return 0
        added = [
            clean_item(
                self._new_id(),
                code=line.code,
                quantity=line.quantity,
                price_type=line.price_type,
                modifiers=line.modifiers,
            )
            for line in wanted
            if all(item.code != line.code for item in found.items)
        ]
        if not added:
            return 0
        items = check_items([*found.items, *added])
        await self._orders.save(
            replace(found, items=items, updated_at=self._now(), updated_by=by or found.updated_by)
        )
        return len(added)

    # ---- diagnoses -----------------------------------------------------------------------------

    async def diagnoses(self, tenant_id: UUID, order_type: str) -> list[str]:
        code = await self._known(tenant_id, order_type)
        return await self._store.diagnoses(tenant_id, code)

    async def save_diagnoses(
        self, tenant_id: UUID, by: UUID, order_type: str, codes: Sequence[str]
    ) -> list[str]:
        """The diagnosis codes the type's orders may carry. A category (`G47.3`) allows the
        codes under it. An empty list allows every code."""
        code = await self._known(tenant_id, order_type)
        cleaned: list[str] = []
        for value in codes:
            if not value.strip():
                continue
            if not is_code(value):
                raise ValidationError(f"{value.strip()[:24]} is not an ICD-10 code")
            text = dotted(value)
            if text not in cleaned:
                cleaned.append(text)
        if len(cleaned) > MAX_DIAGNOSES:
            raise ValidationError(f"a type allows at most {MAX_DIAGNOSES} codes")
        await self._store.replace_diagnoses(tenant_id, code, cleaned)
        await self._capture(tenant_id, by, code)
        return cleaned

    async def rule(self, tenant_id: UUID, order_type: str) -> tuple[DiagnosisRule, frozenset[str]]:
        """The type's diagnosis rule and its allowed codes (implements `DiagnosisRules`)."""
        if not order_type:
            return "any", frozenset()
        found = await self._store.record(tenant_id, order_type)
        rule: DiagnosisRule = found.diagnosis_rule if found is not None else "any"
        if rule == "any":
            return rule, frozenset()
        return rule, frozenset(bare(c) for c in await self._store.diagnoses(tenant_id, order_type))

    # ---- template PDFs -------------------------------------------------------------------------

    async def templates(self, tenant_id: UUID, order_type: str) -> list[TypeTemplate]:
        code = await self._known(tenant_id, order_type)
        return sorted(await self._store.templates(tenant_id, code), key=lambda t: t.position)

    def _need_files(self) -> TypeFiles:
        if self._files is None:
            raise ServiceUnavailableError("documents are not configured")
        return self._files

    async def add_template(
        self,
        tenant_id: UUID,
        by: UUID,
        order_type: str,
        *,
        title: str,
        data: bytes,
        document_kind: str = "OFRM",
    ) -> TypeTemplate:
        code = await self._known(tenant_id, order_type)
        name = clean_text(title, 120)
        if not name:
            raise ValidationError("give the template a title")
        if not _is_pdf(data):
            raise ValidationError("a template is a PDF file")
        if len(data) > MAX_TEMPLATE_BYTES:
            raise ValidationError("a template is at most 10 MB")
        found = await self._store.templates(tenant_id, code)
        if len([t for t in found if t.active]) >= MAX_TEMPLATES:
            raise ValidationError(f"a type has at most {MAX_TEMPLATES} templates")
        kind = document_kind.strip().upper() or "OFRM"
        template_id = self._new_id()
        document_id = await self._need_files().keep(
            tenant_id,
            owner_type=TEMPLATE_OWNER,
            owner_id=template_id,
            kind=kind,
            title=name,
            data=data,
            by=by,
        )
        template = TypeTemplate(
            id=template_id,
            tenant_id=tenant_id,
            order_type=code,
            title=name,
            document_id=document_id,
            document_kind=kind,
            position=len(found),
            created_at=self._now(),
            created_by=by,
        )
        await self._store.save_template(template)
        return template

    async def set_template_active(
        self, tenant_id: UUID, template_id: UUID, active: bool
    ) -> TypeTemplate:
        found = await self._store.template(tenant_id, template_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that template is not in your records")
        changed = replace(found, active=active)
        await self._store.save_template(changed)
        return changed

    async def _order(self, tenant_id: UUID, order_id: UUID) -> Order:
        found = await self._orders.get(tenant_id, order_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that order is not in your records")
        return found

    async def order_record(self, tenant_id: UUID, order_id: UUID) -> OrderTypeRecord:
        """The record of the order's type: what a shipment starts with comes from it."""
        order = await self._order(tenant_id, order_id)
        if not order.order_type:
            return OrderTypeRecord(tenant_id, "")
        return await self.record(tenant_id, order.order_type)

    async def order_templates(self, tenant_id: UUID, order_id: UUID) -> list[TypeTemplate]:
        order = await self._order(tenant_id, order_id)
        if not order.order_type:
            return []
        found = await self._store.templates(tenant_id, order.order_type)
        return sorted((t for t in found if t.active), key=lambda t: t.position)

    async def print_template(
        self, tenant_id: UUID, by: UUID, order_id: UUID, template_id: UUID
    ) -> UUID:
        """The template with a cover page naming the order and contact, kept as a document
        of the order. Returns the document's id."""
        order = await self._order(tenant_id, order_id)
        template = await self._store.template(tenant_id, template_id)
        if (
            template is None
            or template.tenant_id != tenant_id
            or not template.active
            or template.order_type != order.order_type
        ):
            raise NotFoundError("that template is not one of this order's type")
        if self._printer is None or self._people is None:
            raise ServiceUnavailableError("printing is not configured")
        files = self._need_files()
        header = await self._people.header(tenant_id, order.contact_id, order.branch_id)
        header = replace(header, order_number=order.number, printed_on=self._now().date())
        data = self._printer.with_cover(
            header, template.title, await files.read(tenant_id, template.document_id)
        )
        return await files.keep(
            tenant_id,
            owner_type=ORDER_OWNER,
            owner_id=order.id,
            kind=template.document_kind,
            title=f"{template.title} for order {order.number}",
            data=data,
            by=by,
        )

    # ---- messages ------------------------------------------------------------------------------

    def template_keys(self) -> Mapping[str, str]:
        return self._messenger.template_keys() if self._messenger else {}

    async def messages(self, tenant_id: UUID, order_type: str) -> list[TypeMessage]:
        code = await self._known(tenant_id, order_type)
        return await self._store.messages(tenant_id, code)

    async def save_messages(
        self,
        tenant_id: UUID,
        by: UUID,
        order_type: str,
        rows: Sequence[tuple[MessageEvent, str, bool]],
    ) -> list[TypeMessage]:
        """Per event, the orders template to send (empty: none) and whether it goes without a
        person pressing Send."""
        code = await self._known(tenant_id, order_type)
        keys = self.template_keys()
        now = self._now()
        found: dict[MessageEvent, TypeMessage] = {}
        for event, key, auto in rows:
            if not key.strip():
                continue
            if key not in keys:
                raise ValidationError(f"{key} is not one of the order message templates")
            if event in found:
                raise ValidationError("each event has one message")
            found[event] = TypeMessage(tenant_id, code, event, key, auto, now, by)
        await self._store.replace_messages(tenant_id, code, list(found.values()))
        await self._capture(tenant_id, by, code)
        return await self._store.messages(tenant_id, code)

    async def order_messages(self, tenant_id: UUID, order_id: UUID) -> list[TypeMessage]:
        order = await self._order(tenant_id, order_id)
        if not order.order_type:
            return []
        return await self._store.messages(tenant_id, order.order_type)

    async def send_message(
        self, tenant_id: UUID, by: UUID | None, order_id: UUID, event: MessageEvent
    ) -> str:
        """Send the type's message for the event to the order's contact. Messaging asks the
        contact's consent and keeps the quiet hours. Returns the message's status."""
        order = await self._order(tenant_id, order_id)
        chosen = next(
            (
                m
                for m in await self._store.messages(tenant_id, order.order_type)
                if m.event == event
            ),
            None,
        )
        if chosen is None:
            raise NotFoundError("this order type has no message for that")
        if self._messenger is None:
            raise ServiceUnavailableError("messaging is not configured")
        return await self._messenger.send(order, chosen.template_key, event=event, by=by)

    async def send_automatic(self, order: Order, event: MessageEvent, *, key: str = "") -> bool:
        """The type's message for the event, when it is set to go on its own. Only for an
        order a person made: Intake and resupply send their own. A failure is logged by order
        id and left: the move stands."""
        if order.source != "person" or not order.order_type or self._messenger is None:
            return False
        chosen = next(
            (
                m
                for m in await self._store.messages(order.tenant_id, order.order_type)
                if m.event == event and m.auto_send
            ),
            None,
        )
        if chosen is None:
            return False
        try:
            await self._messenger.send(order, chosen.template_key, event=event, by=None, key=key)
        except ValidationError, ConflictError, ServiceUnavailableError, NotFoundError:
            log.info("orders.type_message_not_sent", order_id=str(order.id), event=event)
            return False
        return True

    # ---- outside codes -------------------------------------------------------------------------

    async def codes(self, tenant_id: UUID) -> list[TypeCode]:
        return sorted(
            await self._store.codes(tenant_id),
            key=lambda c: (c.order_type, c.system, c.outside_code),
        )

    async def save_codes(
        self, tenant_id: UUID, by: UUID, order_type: str, rows: Sequence[tuple[str, str]]
    ) -> list[TypeCode]:
        """The codes outside systems use for this type, as (system, code). A code another
        type had for the same system moves to this one."""
        code = await self._known(tenant_id, order_type)
        if len(rows) > MAX_CODES:
            raise ValidationError(f"a type has at most {MAX_CODES} outside codes")
        now = self._now()
        found: dict[tuple[str, str], TypeCode] = {}
        for system, outside in rows:
            item = TypeCode(
                tenant_id, clean_system(system), clean_outside_code(outside), code, now, by
            )
            found[(item.system.casefold(), item.outside_code.casefold())] = item
        await self._store.replace_codes(tenant_id, code, list(found.values()))
        return [c for c in await self.codes(tenant_id) if c.order_type == code]

    async def translate(self, tenant_id: UUID, value: str) -> str:
        """The client's type for a value an outside system sent (see `translate`)."""
        known = [o.code for o in _options(await self._lists.current(tenant_id))]
        return translate(await self._store.codes(tenant_id), value, known)

    async def outside_code(self, tenant_id: UUID, order_type: str, system: str) -> str:
        """The code the outside system uses for the type, or empty."""
        return next(
            (
                c.outside_code
                for c in await self._store.codes(tenant_id)
                if c.order_type == order_type and c.system.casefold() == system.casefold()
            ),
            "",
        )

    # ---- device settings -----------------------------------------------------------------------

    async def fields(self, tenant_id: UUID, order_type: str) -> list[DeviceField]:
        code = await self._known(tenant_id, order_type)
        return sorted(await self._store.fields(tenant_id, code), key=lambda f: f.position)

    async def save_fields(
        self, tenant_id: UUID, by: UUID, order_type: str, items: Sequence[DeviceField]
    ) -> list[DeviceField]:
        code = await self._known(tenant_id, order_type)
        if len(items) > MAX_FIELDS:
            raise ValidationError(f"a type has at most {MAX_FIELDS} device settings")
        now = self._now()
        cleaned: list[DeviceField] = []
        for position, item in enumerate(items):
            found = clean_field(
                replace(
                    item,
                    id=self._new_id(),
                    tenant_id=tenant_id,
                    order_type=code,
                    position=position,
                    updated_at=now,
                    updated_by=by,
                )
            )
            if any(f.key == found.key for f in cleaned):
                raise ValidationError(f"{found.key} is given twice")
            cleaned.append(found)
        await self._store.replace_fields(tenant_id, code, cleaned)
        await self._capture(tenant_id, by, code)
        return await self.fields(tenant_id, code)

    async def device(self, tenant_id: UUID, order_id: UUID) -> DeviceView:
        order = await self._order(tenant_id, order_id)
        fields = await self._store.fields(tenant_id, order.order_type) if order.order_type else []
        values = await self._store.values(tenant_id, order.id) or DeviceValues(tenant_id, order.id)
        return DeviceView(tuple(sorted(fields, key=lambda f: f.position)), values)

    async def save_device(
        self, tenant_id: UUID, by: UUID, order_id: UUID, values: Mapping[str, str]
    ) -> DeviceView:
        """The order's device setting values. A completed or cancelled order's are kept as
        they were."""
        order = await self._order(tenant_id, order_id)
        if order.closed:
            raise ConflictError("a completed or cancelled order is changed only after reopening")
        fields = await self._store.fields(tenant_id, order.order_type) if order.order_type else []
        if not fields:
            raise ValidationError("this order's type has no device settings")
        kept = DeviceValues(tenant_id, order.id, clean_values(fields, values), self._now(), by)
        await self._store.save_values(kept)
        return await self.device(tenant_id, order_id)

    # ---- automatic moves -----------------------------------------------------------------------

    async def auto_moves(self, tenant_id: UUID) -> list[AutoMove]:
        return await self._store.auto_moves(tenant_id)

    async def save_auto_move(self, tenant_id: UUID, by: UUID, move: AutoMove) -> AutoMove:
        if move.order_type.strip():
            await self._known(tenant_id, move.order_type)
        existing = {m.id: m for m in await self._store.auto_moves(tenant_id)}
        now = self._now()
        before = existing.get(move.id)
        available = [c.key for c in REGISTRY if c.available]
        cleaned = clean_auto_move(
            replace(
                move,
                tenant_id=tenant_id,
                created_at=before.created_at if before else now,
                created_by=before.created_by if before else by,
                updated_at=now,
                updated_by=by,
            ),
            available,
        )
        await self._store.save_auto_move(cleaned)
        return cleaned

    async def remove_auto_move(self, tenant_id: UUID, move_id: UUID) -> None:
        if not await self._store.remove_auto_move(tenant_id, move_id):
            raise NotFoundError("that automatic move is not in your records")

    async def run_auto_moves(self, tenant_id: UUID) -> AutoMoveRun:
        """Move each order whose type has an automatic move from its status, once every
        check the move names passes, through the order's own move (the workflow, its checks
        and history), as a timer. An order refused is left as it was."""
        if self._moves is None:
            raise ServiceUnavailableError("order moves are not configured")
        rules = [m for m in await self._store.auto_moves(tenant_id) if m.active]
        looked = moved = 0
        done: set[UUID] = set()
        for status in ("open", "on_hold"):
            if not any(r.from_status == status for r in rules):
                continue
            found, _total = await self._orders.page(
                tenant_id, OrderFilter(status=status), limit=AUTO_MOVE_LIMIT, offset=0
            )
            for order in found:
                if order.id in done:
                    continue
                for rule in moves_for(rules, order.order_type, status):
                    looked += 1
                    if await self._try(order, rule):
                        moved += 1
                        done.add(order.id)
                        break
        return AutoMoveRun(looked, moved)

    async def _try(self, order: Order, rule: AutoMove) -> bool:
        assert self._moves is not None
        outcome = await self._moves.run_checks(order.tenant_id, order.id, status=rule.to_status)
        passed = {r.key for r in outcome.results if r.state == "passed"}
        if not set(rule.checks) <= passed:
            return False
        try:
            if self._savepoints is not None:
                async with self._savepoints.nested():
                    await self._move(order, rule)
            else:
                await self._move(order, rule)
        except (ConflictError, ValidationError, NotFoundError) as refused:
            log.info(
                "orders.auto_move_refused",
                order_id=str(order.id),
                rule_id=str(rule.id),
                reason=type(refused).__name__,
            )
            return False
        return True

    async def _move(self, order: Order, rule: AutoMove) -> None:
        assert self._moves is not None
        await self._moves.move(
            order.tenant_id,
            order.id,
            rule.to_status,
            by_module="orders",
            reason=rule.reason,
            origin="timer",
            expected=rule.from_status,
        )
