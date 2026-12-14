"""The data loader, and the wiring from each kind it loads to the module that owns it.

`loader` imports no other module. Here, on the tenant's session, each kind is made and
changed through its owner module's own service, with the owner's own checks, and read back
through the owner: reference list values through `reference`'s lists (the value merged
into its list), branches through `tenants`' organization setup (as staff), directory people
and places through `directory`, payers, policies and authorizations through `coverage`,
contacts and their links through `contacts`, orders and their items through `orders`,
documents through `documents` (the bytes to the object store), inventory locations, items
and stock through `inventory` (stock received once, as a movement), fee schedules and
their lines through `billing` (the lines of a schedule as one new version) and vendors
through `payables`.

A record the loader makes carries `source` "legacy" and its `legacy_id`, set by the
owner's own add, and is added by `LOADER` (no signed-in person). An order's items, a
document's file and a fee line keep their `legacy_id` only in the loader's entries: their
owners keep none for them.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.billing.wiring import pricing_service
from connect.composition.contacts.wiring import contact_service
from connect.composition.coverage.wiring import authorization_service, payer_service, policy_service
from connect.composition.directory.wiring import directory_service
from connect.composition.documents.wiring import document_service, object_store
from connect.composition.inventory.wiring import inventory_service
from connect.composition.orders.order_types import OrderTypeList
from connect.composition.orders.wiring import order_lists, order_service
from connect.composition.payables.wiring import payables_service
from connect.composition.reference.wiring import list_registry, owner_lists
from connect.integrations.ports import DocumentSource
from connect.modules.billing.domain.pricing import FeeLine
from connect.modules.contacts.domain.people import Person
from connect.modules.contacts.infrastructure.repository import SqlContactStore
from connect.modules.coverage.domain.authorizations import Authorization
from connect.modules.coverage.domain.payers import Payer
from connect.modules.coverage.domain.policies import Policy
from connect.modules.directory.domain.entries import Person as DirectoryPerson
from connect.modules.directory.domain.entries import Place
from connect.modules.documents.application.ports import FileStore
from connect.modules.inventory.application.service import Actor as StockActor
from connect.modules.loader.api.dependencies import LoaderRuntime
from connect.modules.loader.application.ports import GroupTarget, NotUpdatable, Target
from connect.modules.loader.application.service import LoaderService
from connect.modules.loader.application.staging import STALL_AFTER, StagingService
from connect.modules.loader.application.staging_ports import SourceInfo, StaticSources
from connect.modules.loader.infrastructure.repository import SqlLoaderStore
from connect.modules.loader.infrastructure.sheets import read_sheet
from connect.modules.loader.infrastructure.staging_repository import (
    SqlBatchStore,
    SqlProgressSink,
)
from connect.modules.orders.application.order_types import OrderTypeService
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.orders.application.type_profiles import TypeImportService, TypeProfileService
from connect.modules.orders.infrastructure.order_types import SqlOrderTypeStore
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.modules.orders.infrastructure.type_profiles import (
    SqlTypeImportStore,
    SqlTypeProfileStore,
)
from connect.modules.payables.application.service import VendorDraft
from connect.modules.reference.domain.lists import Option
from connect.modules.tenants.application.setup import Actor, BranchInput, OrganizationSetup
from connect.modules.tenants.domain.organization import Address
from connect.modules.tenants.domain.tenant import Tenant, TenantId
from connect.modules.tenants.infrastructure.setup_repository import (
    SqlBranchStore,
    SqlProfileStore,
    SqlSkipStore,
)
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases

LOADER = UUID(int=1)
"""Who adds a loaded record: the data loader, run by staff, not a signed-in person."""
_STAFF = Actor(user_id=LOADER, is_staff=True, role=None)


def _text(**fields: object) -> str:
    """The loaded fields of a record, as one line of text."""
    return "\x1f".join(f"{name}={value}" for name, value in sorted(fields.items()))


def _s(row: Mapping[str, Any], name: str) -> str:
    value = row.get(name)
    return "" if value is None else str(value)


def _b(row: Mapping[str, Any], name: str, default: bool = False) -> bool:
    value = row.get(name)
    return default if value is None else bool(value)


def _i(row: Mapping[str, Any], name: str, default: int | None = None) -> int | None:
    value = row.get(name)
    return default if value is None else int(value)


def _id(row: Mapping[str, Any], name: str) -> UUID | None:
    value = row.get(name)
    return value if isinstance(value, UUID) else None


def _need(row: Mapping[str, Any], name: str) -> UUID:
    value = _id(row, name)
    if value is None:
        raise NotFoundError(f"the {name} it names is not loaded")
    return value


# ---- reference ---------------------------------------------------------------------------


def _value_id(owner: str, key: str, code: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"connect-load:reference:{owner}:{key}:{code.lower()}")


class ReferenceValues:
    """A value merged into its list: a new code is added at the end, a known one takes
    the label and whether it is active. A list a client may not edit is refused."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _options(self, tenant_id: UUID, owner: str, key: str) -> tuple[Any, list[Option]]:
        lists = owner_lists(owner)(self._session)
        found = next((d for d in await lists.current(tenant_id) if d.key == key), None)
        if found is None:
            raise ValidationError("the list it names is not one of the organization's lists")
        return lists, list(found.options)

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        owner, key, code = _s(row, "list_owner"), _s(row, "list_key"), _s(row, "code")
        lists, options = await self._options(tenant_id, owner, key)
        value = Option(code=code, label=_s(row, "label"), active=_b(row, "active", True))
        kept = [value if o.code.lower() == code.lower() else o for o in options]
        if not any(o.code.lower() == code.lower() for o in options):
            kept.append(value)
        await lists.save(tenant_id, key, kept)
        return _value_id(owner, key, code)

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        await self.create(tenant_id, row)

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        owner, key, code = _s(row, "list_owner"), _s(row, "list_key"), _s(row, "code")
        if list_registry().get(owner, key) is None:
            return None
        _lists, options = await self._options(tenant_id, owner, key)
        found = next((o for o in options if o.code.lower() == code.lower()), None)
        return None if found is None else _text(label=found.label, active=found.active)


# ---- branches ----------------------------------------------------------------------------


class _KnownTenant:
    """The organization the command found in the registry: organization setup asks it is
    there, and nothing else."""

    def __init__(self, tenant_id: UUID) -> None:
        now = utcnow()
        self._tenant = Tenant(
            id=TenantId(tenant_id),
            name="",
            slug="",
            healthcare_enabled=False,
            created_at=now,
            updated_at=now,
        )

    async def get(self, tenant_id: UUID) -> Tenant | None:
        return self._tenant if tenant_id == self._tenant.id.value else None

    async def request_go_live(self, tenant_id: UUID) -> bool:
        return False


class _Nothing:
    """Organization setup's people, invitations and notices, which adding a branch never
    uses."""

    def __getattr__(self, name: str) -> Any:
        raise RuntimeError("the loader adds branches only")


class Branches:
    def __init__(self, session: AsyncSession, tenant_id: UUID) -> None:
        nothing: Any = _Nothing()
        self._setup = OrganizationSetup(
            tenants=_KnownTenant(tenant_id),
            profiles=SqlProfileStore(session),
            branches=SqlBranchStore(session),
            skips=SqlSkipStore(session),
            members=nothing,
            invitations=nothing,
            outbox=nothing,
        )

    @staticmethod
    def _input(row: Mapping[str, Any]) -> BranchInput:
        return BranchInput(
            name=_s(row, "name"),
            address=Address(
                line1=_s(row, "line1"),
                line2=_s(row, "line2"),
                city=_s(row, "city"),
                state=_s(row, "state"),
                postal_code=_s(row, "zip"),
            ),
            phone=_s(row, "phone"),
            npi=_s(row, "npi"),
            tax_id=_s(row, "tax_id"),
            ptan=_s(row, "ptan"),
            taxonomy_code=_s(row, "taxonomy_code"),
            time_zone=_s(row, "time_zone"),
            default_billing=_b(row, "default_billing"),
        )

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        added = await self._setup.add_branch(
            _STAFF, tenant_id, self._input(row), legacy_id=_s(row, "legacy_id")
        )
        return added.id

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        await self._setup.update_branch(_STAFF, tenant_id, record_id, self._input(row))

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        found = next(
            (b for b in await self._setup.branches(_STAFF, tenant_id) if b.id == record_id), None
        )
        if found is None:
            return None
        return _text(
            name=found.name,
            address=found.address,
            phone=found.phone,
            npi=found.npi,
            tax_id=found.tax_id,
            ptan=found.ptan,
            taxonomy=found.taxonomy_code,
            zone=found.time_zone,
            default=found.default_billing,
        )


# ---- directory ---------------------------------------------------------------------------


class DirectoryPeople:
    def __init__(self, session: AsyncSession) -> None:
        self._directory = directory_service(session)

    @staticmethod
    def _person(tenant_id: UUID, row: Mapping[str, Any]) -> DirectoryPerson:
        now = utcnow()
        return DirectoryPerson(
            id=uuid4(),
            tenant_id=tenant_id,
            first_name=_s(row, "first_name"),
            last_name=_s(row, "last_name"),
            created_at=now,
            updated_at=now,
            credential=_s(row, "credential"),
            npi=_s(row, "npi"),
            specialty=_s(row, "specialty"),
            phone=_s(row, "phone"),
            fax=_s(row, "fax"),
            email=_s(row, "email"),
            line1=_s(row, "line1"),
            line2=_s(row, "line2"),
            city=_s(row, "city"),
            state=_s(row, "state"),
            zip=_s(row, "zip"),
            practice_name=_s(row, "practice_name"),
            notes=_s(row, "notes"),
        )

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        added = await self._directory.add_person(
            tenant_id, LOADER, self._person(tenant_id, row), legacy_id=_s(row, "legacy_id")
        )
        return added.id

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        await self._directory.change_person(
            tenant_id, LOADER, record_id, self._person(tenant_id, row)
        )

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        try:
            p = await self._directory.existing_person(tenant_id, record_id)
        except NotFoundError:
            return None
        return _text(
            first=p.first_name,
            last=p.last_name,
            credential=p.credential,
            npi=p.npi,
            specialty=p.specialty,
            phone=p.phone,
            fax=p.fax,
            email=p.email,
            line1=p.line1,
            line2=p.line2,
            city=p.city,
            state=p.state,
            zip=p.zip,
            practice=p.practice_name,
            notes=p.notes,
        )


class DirectoryPlaces:
    def __init__(self, session: AsyncSession) -> None:
        self._directory = directory_service(session)

    @staticmethod
    def _place(tenant_id: UUID, row: Mapping[str, Any]) -> Place:
        now = utcnow()
        return Place(
            id=uuid4(),
            tenant_id=tenant_id,
            name=_s(row, "name"),
            created_at=now,
            updated_at=now,
            kind=_s(row, "kind"),
            npi=_s(row, "npi"),
            phone=_s(row, "phone"),
            fax=_s(row, "fax"),
            line1=_s(row, "line1"),
            line2=_s(row, "line2"),
            city=_s(row, "city"),
            state=_s(row, "state"),
            zip=_s(row, "zip"),
            notes=_s(row, "notes"),
        )

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        added = await self._directory.add_place(
            tenant_id, LOADER, self._place(tenant_id, row), legacy_id=_s(row, "legacy_id")
        )
        return added.id

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        await self._directory.change_place(
            tenant_id, LOADER, record_id, self._place(tenant_id, row)
        )

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        try:
            p = await self._directory.existing_place(tenant_id, record_id)
        except NotFoundError:
            return None
        return _text(
            name=p.name,
            kind=p.kind,
            npi=p.npi,
            phone=p.phone,
            fax=p.fax,
            line1=p.line1,
            line2=p.line2,
            city=p.city,
            state=p.state,
            zip=p.zip,
            notes=p.notes,
        )


# ---- coverage ------------------------------------------------------------------------------


def _payer_record(payer_id: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"connect-load:payer:{payer_id.strip().upper()}")


class Payers:
    """A payer is known by its payer id; the loader names it by an id made from that."""

    def __init__(self, session: AsyncSession) -> None:
        self._payers = payer_service(session)

    @staticmethod
    def _payer(row: Mapping[str, Any]) -> Payer:
        return Payer(
            payer_id=_s(row, "payer_id"),
            name=_s(row, "name"),
            phone=_s(row, "phone"),
            fax=_s(row, "fax"),
            claims_address=_s(row, "claims_address"),
            website=_s(row, "website"),
            medicare=_b(row, "medicare"),
            appeal_days=_i(row, "appeal_days", 60) or 60,
            notes=_s(row, "notes"),
        )

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        added = await self._payers.add(tenant_id, self._payer(row), legacy_id=_s(row, "legacy_id"))
        return _payer_record(added.payer_id)

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        await self._payers.change(tenant_id, _s(row, "payer_id"), self._payer(row))

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        try:
            p = await self._payers.existing(tenant_id, _s(row, "payer_id"))
        except NotFoundError:
            return None
        if _payer_record(p.payer_id) != record_id:
            return None
        return _text(
            name=p.name,
            phone=p.phone,
            fax=p.fax,
            claims=p.claims_address,
            web=p.website,
            medicare=p.medicare,
            appeal=p.appeal_days,
            notes=p.notes,
        )


class Policies:
    def __init__(self, session: AsyncSession) -> None:
        self._policies = policy_service(session)

    @staticmethod
    def _policy(tenant_id: UUID, row: Mapping[str, Any]) -> Policy:
        now = utcnow()
        return Policy(
            id=uuid4(),
            tenant_id=tenant_id,
            contact_id=_need(row, "contact"),
            level=_s(row, "level"),
            created_at=now,
            updated_at=now,
            payer_id=_s(row, "payer_id"),
            member_id=_s(row, "member_id"),
            group_number=_s(row, "group_number"),
            starts=_s(row, "starts"),
            ends=_s(row, "ends"),
        )

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        added = await self._policies.add(
            tenant_id, LOADER, self._policy(tenant_id, row), legacy_id=_s(row, "legacy_id")
        )
        return added.id

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        await self._policies.change(tenant_id, LOADER, record_id, self._policy(tenant_id, row))

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        p = await self._policies.policy(tenant_id, record_id)
        if p is None:
            return None
        return _text(
            contact=p.contact_id,
            level=p.level,
            payer=p.payer_id,
            member=p.member_id,
            group=p.group_number,
            starts=p.starts,
            ends=p.ends,
            active=p.active,
        )


class Authorizations:
    """Loaded as a draft with the payer's number, dates and units; the payer's decision is
    recorded again by a person (decision L6)."""

    def __init__(self, session: AsyncSession) -> None:
        self._authorizations = authorization_service(session)

    @staticmethod
    def _authorization(tenant_id: UUID, row: Mapping[str, Any]) -> Authorization:
        now = utcnow()
        kind, channel = _s(row, "kind"), _s(row, "channel")
        if kind not in ("first", "resubmission", "appeal", "renewal"):
            raise ValidationError("the kind is first, resubmission, appeal or renewal")
        if channel not in ("portal", "fax", "phone"):
            raise ValidationError("the channel is portal, fax or phone")
        return Authorization(
            id=uuid4(),
            tenant_id=tenant_id,
            case_id=None,
            order_id=_need(row, "order"),
            kind=kind,
            payer_id=_s(row, "payer_id"),
            payer_name="",
            channel=channel,
            status="drafted",
            created_at=now,
            updated_at=now,
            reference=_s(row, "reference"),
            number=_s(row, "number"),
            starts=_s(row, "starts"),
            ends=_s(row, "ends"),
            units=_i(row, "units"),
        )

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        added = await self._authorizations.add(
            tenant_id, LOADER, self._authorization(tenant_id, row), legacy_id=_s(row, "legacy_id")
        )
        return added.authorization.id

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        before = await self._authorizations.existing(tenant_id, record_id)
        if before.payer_id != _s(row, "payer_id").strip() or before.order_id != _need(row, "order"):
            raise NotUpdatable("an authorization's order and payer are fixed once loaded")
        await self._authorizations.change(
            tenant_id, LOADER, record_id, self._authorization(tenant_id, row)
        )

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        try:
            a = await self._authorizations.existing(tenant_id, record_id)
        except NotFoundError:
            return None
        return _text(
            order=a.order_id,
            payer=a.payer_id,
            kind=a.kind,
            channel=a.channel,
            reference=a.reference,
            number=a.number,
            starts=a.starts,
            ends=a.ends,
            units=a.units,
            status=a.status,
        )


# ---- contacts ------------------------------------------------------------------------------


class Contacts:
    """A possible second record of someone on file is not added: a person decides."""

    def __init__(self, session: AsyncSession) -> None:
        self._contacts = contact_service(session)

    @staticmethod
    def _person(tenant_id: UUID, row: Mapping[str, Any]) -> Person:
        now = utcnow()
        return Person(
            id=uuid4(),
            tenant_id=tenant_id,
            first_name=_s(row, "first_name"),
            last_name=_s(row, "last_name"),
            created_at=now,
            updated_at=now,
            dob=_s(row, "dob"),
            middle_name=_s(row, "middle_name"),
            gender=_s(row, "gender"),
            phone=_s(row, "phone"),
            mobile=_s(row, "mobile"),
            email=_s(row, "email"),
            address=_s(row, "address"),
            address2=_s(row, "address2"),
            city=_s(row, "city"),
            state=_s(row, "state"),
            zip=_s(row, "zip"),
        )

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        added = await self._contacts.add(
            tenant_id, LOADER, self._person(tenant_id, row), legacy_id=_s(row, "legacy_id")
        )
        if added.contact is None:
            raise NotUpdatable("a contact on file may be the same person: a person decides")
        return added.contact.id

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        await self._contacts.change(tenant_id, LOADER, record_id, self._person(tenant_id, row))

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        p = await self._contacts.get(tenant_id, record_id)
        if p is None or p.id != record_id:
            return None
        return _text(
            first=p.first_name,
            middle=p.middle_name,
            last=p.last_name,
            dob=p.dob,
            gender=p.gender,
            phone=p.phone,
            mobile=p.mobile,
            email=p.email,
            address=p.address,
            address2=p.address2,
            city=p.city,
            state=p.state,
            zip=p.zip,
        )


class ContactLinks:
    def __init__(self, session: AsyncSession) -> None:
        self._contacts = contact_service(session)
        self._store = SqlContactStore(session)

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        link = await self._contacts.add_link(
            tenant_id,
            LOADER,
            _need(row, "contact"),
            _need(row, "linked_contact"),
            _s(row, "kind"),
            _s(row, "notes"),
            legacy_id=_s(row, "legacy_id"),
        )
        return link.id

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        found = await self._store.get_link(tenant_id, record_id)
        if found is None:
            raise NotFoundError("the link it made is no longer there")
        if (found.contact_id, found.linked_contact_id) != (
            _need(row, "contact"),
            _need(row, "linked_contact"),
        ):
            raise NotUpdatable("a link's two contacts are fixed once loaded")
        await self._contacts.change_link(
            tenant_id, found.contact_id, record_id, _s(row, "kind"), _s(row, "notes")
        )

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        found = await self._store.get_link(tenant_id, record_id)
        if found is None:
            return None
        return _text(
            contact=found.contact_id,
            linked=found.linked_contact_id,
            kind=found.kind,
            notes=found.notes,
        )


# ---- orders --------------------------------------------------------------------------------


class Orders:
    """Loaded as a person adds one: open, with the organization's next number; the number
    it had is kept as its external id when the file gives one."""

    def __init__(self, session: AsyncSession) -> None:
        self._orders = order_service(session)

    @staticmethod
    def _draft(row: Mapping[str, Any]) -> OrderDraft:
        return OrderDraft(
            contact_id=_need(row, "contact"),
            order_type=_s(row, "order_type"),
            branch_id=_id(row, "branch"),
            order_date=_s(row, "order_date"),
            needed_date=_s(row, "needed_date"),
            self_pay=_b(row, "self_pay"),
            prescriber_name=_s(row, "prescriber_name"),
            prescriber_npi=_s(row, "prescriber_npi"),
            external_id=_s(row, "external_id"),
        )

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        added = await self._orders.add(
            tenant_id, LOADER, self._draft(row), legacy_id=_s(row, "legacy_id")
        )
        return added.id

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        await self._orders.change(tenant_id, LOADER, record_id, self._draft(row))

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        o = await self._orders.get(tenant_id, record_id)
        if o is None:
            return None
        return _text(
            contact=o.contact_id,
            type=o.order_type,
            branch=o.branch_id,
            date=o.order_date,
            needed=o.needed_date,
            self_pay=o.self_pay,
            prescriber=o.prescriber_name,
            npi=o.prescriber_npi,
            external=o.external_id,
        )


class OrderItems:
    def __init__(self, session: AsyncSession) -> None:
        self._orders = order_service(session)

    @staticmethod
    def _draft(row: Mapping[str, Any]) -> ItemDraft:
        modifiers = row.get("modifiers") or []
        return ItemDraft(
            code=_s(row, "code"),
            quantity=_i(row, "quantity", 1) or 1,
            charge_cents=_i(row, "charge_cents"),
            price_type=_s(row, "price_type"),
            modifiers=tuple(str(m) for m in modifiers),
        )

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        order_id = _need(row, "order")
        before = {i.id for i in (await self._orders.existing(tenant_id, order_id)).items}
        after = await self._orders.add_item(tenant_id, LOADER, order_id, self._draft(row))
        (added,) = [i.id for i in after.items if i.id not in before]
        return added

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        await self._orders.change_item(
            tenant_id, LOADER, _need(row, "order"), record_id, self._draft(row)
        )

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        order_id = _id(row, "order")
        order = await self._orders.get(tenant_id, order_id) if order_id else None
        found = next((i for i in order.items if i.id == record_id), None) if order else None
        if found is None:
            return None
        return _text(
            code=found.code,
            quantity=found.quantity,
            charge=found.charge_cents,
            price_type=found.price_type,
            modifiers=found.modifiers,
        )


# ---- documents -----------------------------------------------------------------------------


class Documents:
    """The bytes go to the object store through documents. A loaded document's file is
    never replaced by a load: a changed file is a conflict."""

    def __init__(self, session: AsyncSession, files: FileStore) -> None:
        self._documents = document_service(session, files)

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        data = row.get("data")
        if not isinstance(data, bytes):
            raise ValidationError("the file was not read")
        added = await self._documents.upload(
            tenant_id,
            LOADER,
            owner_type="contact" if _s(row, "owner_kind") == "contact" else "order",
            owner_id=_need(row, "owner"),
            kind=_s(row, "kind"),
            title=_s(row, "title"),
            data=data,
            content_type=_s(row, "content_type"),
            legacy_id=_s(row, "legacy_id"),
        )
        return added.id

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        found = await self._documents.existing(tenant_id, record_id)
        if found.sha256 != _s(row, "sha256") or found.owner_id != _need(row, "owner"):
            raise NotUpdatable("a loaded document's file and record are fixed")
        await self._documents.change(
            tenant_id, record_id, kind=_s(row, "kind"), title=_s(row, "title")
        )

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        d = await self._documents.get(tenant_id, record_id)
        if d is None:
            return None
        return _text(
            kind=d.kind, title=d.title, owner=d.owner_type, owner_id=d.owner_id, sha=d.sha256
        )


# ---- inventory -----------------------------------------------------------------------------


class InventoryLocations:
    def __init__(self, session: AsyncSession) -> None:
        self._inventory = inventory_service(session)

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        kind = _s(row, "kind")
        if kind not in ("warehouse", "vehicle", "shelf"):
            raise ValidationError("a location is a warehouse, a vehicle or a shelf")
        added = await self._inventory.add_location(
            tenant_id,
            code=_s(row, "code"),
            name=_s(row, "name"),
            kind=kind,
            branch_id=_id(row, "branch"),
            legacy_id=_s(row, "legacy_id"),
        )
        return added.id

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        found = await self._inventory.location(tenant_id, record_id)
        if (found.code, found.kind) != (_s(row, "code").upper(), _s(row, "kind")) and (
            found.code,
            found.kind,
        ) != (_s(row, "code"), _s(row, "kind")):
            raise NotUpdatable("a location's code and kind are fixed once loaded")
        await self._inventory.change_location(
            tenant_id, record_id, name=_s(row, "name"), branch_id=_id(row, "branch"), active=True
        )

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        try:
            found = await self._inventory.location(tenant_id, record_id)
        except NotFoundError:
            return None
        return _text(
            code=found.code,
            name=found.name,
            kind=found.kind,
            branch=found.branch_id,
            active=found.active,
        )


class InventoryItems:
    def __init__(self, session: AsyncSession) -> None:
        self._inventory = inventory_service(session)

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        added = await self._inventory.add_item(
            tenant_id,
            code=_s(row, "code"),
            name=_s(row, "name"),
            billing_code=_s(row, "billing_code"),
            manufacturer=_s(row, "manufacturer"),
            unit=_s(row, "unit") or "each",
            serialized=_b(row, "serialized"),
            lot_tracked=_b(row, "lot_tracked"),
            reorder_point=_i(row, "reorder_point", 0) or 0,
            legacy_id=_s(row, "legacy_id"),
        )
        return added.id

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        found = await self._inventory.item(tenant_id, record_id)
        if (found.serialized, found.lot_tracked) != (_b(row, "serialized"), _b(row, "lot_tracked")):
            raise NotUpdatable("whether an item is serialized or lot-tracked is fixed")
        await self._inventory.change_item(
            tenant_id,
            record_id,
            name=_s(row, "name"),
            billing_code=_s(row, "billing_code"),
            manufacturer=_s(row, "manufacturer"),
            unit=_s(row, "unit") or "each",
            reorder_point=_i(row, "reorder_point", 0) or 0,
            active=True,
        )

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        try:
            i = await self._inventory.item(tenant_id, record_id)
        except NotFoundError:
            return None
        return _text(
            code=i.code,
            name=i.name,
            billing=i.billing_code,
            maker=i.manufacturer,
            unit=i.unit,
            serialized=i.serialized,
            lots=i.lot_tracked,
            reorder=i.reorder_point,
        )


class InventoryStock:
    """Stock on hand is received once, as a movement with the reason "loaded". A changed row
    is a conflict: stock changes only by a movement a person makes."""

    def __init__(self, session: AsyncSession) -> None:
        self._inventory = inventory_service(session)

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        item = await self._inventory.item(tenant_id, _need(row, "item"))
        if item.serialized:
            raise ValidationError(
                "stock of a serialized item is loaded with its serial numbers, which this"
                " format does not carry"
            )
        expires = _s(row, "expires_on")

        moved = await self._inventory.receive(
            tenant_id,
            StockActor(module="loader"),
            item_id=item.id,
            location_id=_need(row, "location"),
            quantity=_i(row, "quantity", 0) or 0,
            lot=_s(row, "lot"),
            expires_on=date.fromisoformat(expires) if expires else None,
            reason="loaded",
        )
        return moved[0].id

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        raise NotUpdatable("stock changes only by a movement in inventory")

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        return f"movement={record_id}"


# ---- billing -------------------------------------------------------------------------------


class FeeSchedules:
    def __init__(self, session: AsyncSession) -> None:
        self._pricing = pricing_service(session)

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        added = await self._pricing.add_schedule(
            tenant_id,
            LOADER,
            name=_s(row, "name"),
            payer_id=_s(row, "payer_id"),
            branch_id=_id(row, "branch"),
            region=_s(row, "region"),
            currency=_s(row, "currency"),
            source="legacy",
            legacy_id=_s(row, "legacy_id"),
        )
        return added.id

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        found = await self._pricing.schedule(tenant_id, record_id)
        if (found.payer_id, found.branch_id) != (_s(row, "payer_id").strip(), _id(row, "branch")):
            raise NotUpdatable("a schedule's payer, branch, region and currency are fixed")
        await self._pricing.change_schedule(
            tenant_id, LOADER, record_id, name=_s(row, "name"), active=True
        )

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        try:
            s = await self._pricing.schedule(tenant_id, record_id)
        except NotFoundError:
            return None
        return _text(
            name=s.name,
            payer=s.payer_id,
            branch=s.branch_id,
            region=s.region,
            currency=s.currency,
            active=s.active,
        )


class FeeLines:
    """A schedule's lines in the files are saved together as one new version."""

    def __init__(self, session: AsyncSession) -> None:
        self._pricing = pricing_service(session)

    async def save_group(
        self, tenant_id: UUID, parent_id: UUID, rows: Sequence[Mapping[str, Any]]
    ) -> dict[str, UUID]:
        lines = [
            FeeLine(
                id=uuid4(),
                code=_s(row, "code"),
                charge_cents=_i(row, "charge_cents", 0) or 0,
                price_type=_s(row, "price_type"),
                allowed_cents=_i(row, "allowed_cents"),
                modifiers=tuple(str(m) for m in row.get("modifiers") or []),
                rental_month_from=_i(row, "rental_month_from"),
                rental_month_to=_i(row, "rental_month_to"),
            )
            for row in rows
        ]
        _version, kept = await self._pricing.add_version(
            tenant_id, LOADER, parent_id, lines, note="loaded", by_module="loader"
        )
        if len(kept) != len(rows):
            raise ValidationError("the schedule did not keep every line")
        return {_s(row, "legacy_id"): line.id for row, line in zip(rows, kept, strict=True)}

    async def group_state(self, tenant_id: UUID, parent_id: UUID) -> str | None:
        versions = await self._pricing.versions(tenant_id, parent_id)
        if not versions:
            return None
        latest = max(versions, key=lambda v: v.number)
        return f"version={latest.id}"


# ---- payables ------------------------------------------------------------------------------


class Vendors:
    def __init__(self, session: AsyncSession) -> None:
        self._payables = payables_service(session)

    @staticmethod
    def _draft(row: Mapping[str, Any]) -> VendorDraft:
        return VendorDraft(
            name=_s(row, "name"),
            code=_s(row, "code"),
            email=_s(row, "email"),
            phone=_s(row, "phone"),
            terms_days=_i(row, "terms_days", 30) or 30,
            currency=_s(row, "currency") or "USD",
            active=_b(row, "active", True),
        )

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        added = await self._payables.add_vendor(
            tenant_id, LOADER, self._draft(row), legacy_id=_s(row, "legacy_id")
        )
        return added.id

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        await self._payables.change_vendor(tenant_id, record_id, self._draft(row))

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        try:
            v = await self._payables.vendor(tenant_id, record_id)
        except NotFoundError:
            return None
        return _text(
            name=v.name,
            code=v.code,
            email=v.email,
            phone=v.phone,
            terms=v.terms_days,
            currency=v.currency,
            active=v.active,
        )


# ---- order types and AI configs, as drafts (t_0095) ------------------------------------------

_DRAFT_KEPT = (
    "a loaded order type is a draft and is never overwritten: accept or dismiss it in the app"
)


def _type_imports(session: AsyncSession) -> TypeImportService:
    """Staging needs no files or messages: the type setup is built on the session alone."""
    types = OrderTypeService(
        SqlOrderTypeStore(session), SqlOrderStore(session), order_lists(session)
    )
    return TypeImportService(
        SqlTypeImportStore(session),
        types,
        OrderTypeList(session),
        order_lists(session),
        TypeProfileService(SqlTypeProfileStore(session), types),
    )


def _provenance(kind: str, row: Mapping[str, Any]) -> dict[str, str]:
    return {
        "loader": "connect-load",
        "kind": kind,
        "legacy_id": _s(row, "legacy_id"),
        "file": f"{kind}.csv",
    }


class _TypeDrafts:
    kind = ""

    def __init__(self, session: AsyncSession) -> None:
        self._imports = _type_imports(session)

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        raise NotUpdatable(_DRAFT_KEPT)

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        try:
            item = await self._imports.get(tenant_id, record_id)
        except NotFoundError:
            return None
        return _text(code=item.code, name=item.name, **{k: item.data[k] for k in sorted(item.data)})


class OrderTypeImports(_TypeDrafts):
    """An order type of the existing product, kept by orders as a draft."""

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        item = await self._imports.stage_order_type(tenant_id, row, _provenance("order_types", row))
        return item.id


class OrderTypeAiConfigImports(_TypeDrafts):
    """An order type's AI config of the existing product, kept by orders as a draft."""

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        item = await self._imports.stage_ai_config(
            tenant_id,
            row,
            _provenance("order_type_ai_configs", row),
            order_type_import=_id(row, "order_type"),
        )
        return item.id


def loader_with(session: AsyncSession, tenant_id: UUID, files: FileStore) -> LoaderService:
    """The loader on one organization's session, every kind wired to its owner."""
    targets: dict[str, Target] = {
        "reference_values": ReferenceValues(session),
        "branches": Branches(session, tenant_id),
        "directory_people": DirectoryPeople(session),
        "directory_places": DirectoryPlaces(session),
        "payers": Payers(session),
        "contacts": Contacts(session),
        "contact_links": ContactLinks(session),
        "policies": Policies(session),
        "orders": Orders(session),
        "order_items": OrderItems(session),
        "authorizations": Authorizations(session),
        "documents": Documents(session, files),
        "inventory_locations": InventoryLocations(session),
        "inventory_items": InventoryItems(session),
        "inventory_stock": InventoryStock(session),
        "fee_schedules": FeeSchedules(session),
        "vendors": Vendors(session),
        "order_types": OrderTypeImports(session),
        "order_type_ai_configs": OrderTypeAiConfigImports(session),
    }
    groups: dict[str, GroupTarget] = {"fee_lines": FeeLines(session)}
    return LoaderService(SqlLoaderStore(session), targets=targets, groups=groups)


LoaderFactory = Callable[[AsyncSession, UUID], LoaderService]


def loader_sources(settings: Settings) -> StaticSources:
    """The buckets staff may stage a file from: each name in `loader_s3_bucket` (comma
    separated), read with the one key. Without the key or a bucket the source is listed as
    not set up; it needs the owner's AWS account."""
    from connect.integrations.storage.s3.source import S3DocumentSource

    buckets = [b.strip() for b in settings.loader_s3_bucket.split(",") if b.strip()]
    keyed = bool(settings.loader_s3_access_key_id and settings.loader_s3_secret_access_key)
    entries: list[tuple[SourceInfo, DocumentSource | None]] = []
    for bucket in buckets:
        source = S3DocumentSource(
            bucket=bucket,
            region=settings.loader_s3_region,
            access_key_id=settings.loader_s3_access_key_id,
            secret_access_key=settings.loader_s3_secret_access_key,
            endpoint_url=settings.loader_s3_endpoint_url,
        )
        info = SourceInfo(key=bucket, label=f"Amazon S3: {bucket}", bucket=bucket, configured=keyed)
        entries.append((info, source if keyed else None))
    if not entries:
        entries.append((SourceInfo(key="s3", label="Amazon S3", bucket="", configured=False), None))
    return StaticSources(entries)


def build_loader_runtime(settings: Settings) -> LoaderRuntime:
    """The staff loader routes: the loader on a tenant's session and the buckets."""
    files = object_store(settings)
    return LoaderRuntime(
        loader=lambda session, tenant_id: loader_with(session, tenant_id, files),
        sources=loader_sources(settings),
        keep_days=settings.loader_batch_keep_days,
        max_rows=settings.loader_batch_max_rows,
    )


def staging_with(
    session: AsyncSession,
    tenant_id: UUID,
    settings: Settings,
    *,
    progress: SqlProgressSink | None = None,
) -> StagingService:
    """Staged batches on one organization's session, for the scheduler's loader jobs."""
    return StagingService(
        SqlBatchStore(session),
        loader_with(session, tenant_id, object_store(settings)),
        reader=read_sheet,
        keep_days=settings.loader_batch_keep_days,
        max_rows=settings.loader_batch_max_rows,
        progress=progress,
    )


_log = structlog.get_logger(__name__)
_running: dict[UUID, asyncio.Task[None]] = {}
"""The organizations whose queued loader jobs this process is running now."""


async def run_loader_jobs(settings: Settings, tenant_id: UUID) -> int:
    """Run one organization's queued loader jobs, oldest first, as the worker: the work on
    one session, how far it is on a second, committed as it goes. Returns how many ran."""
    databases = get_databases(settings)
    async with (
        databases.tenant(tenant_id, role="worker") as session,
        databases.tenant(tenant_id, role="worker") as side,
    ):
        staging = staging_with(session, tenant_id, settings, progress=SqlProgressSink(side, utcnow))
        try:
            ran = await staging.run_queued(tenant_id)
            await session.commit()
        except Exception:
            await session.rollback()
            await side.rollback()
            raise
    return ran


def start_loader_jobs(settings: Settings, tenant_id: UUID) -> bool:
    """Start running an organization's queued loader jobs beside the scheduler, so a large
    file does not hold up every other job. One runner per organization at a time; False
    when one is running already (it picks up what was queued meanwhile)."""
    found = _running.get(tenant_id)
    if found is not None and not found.done():
        return False

    async def drain() -> None:
        try:
            while await run_loader_jobs(settings, tenant_id):
                pass
        except Exception:
            _log.exception("loader.batch_jobs_failed", tenant_id=str(tenant_id))
        finally:
            _running.pop(tenant_id, None)

    _running[tenant_id] = asyncio.create_task(drain())
    return True


async def loader_jobs_waiting(session: AsyncSession, tenant_id: UUID) -> int:
    """Queued loader jobs, and running ones that went quiet, in one organization."""
    store = SqlBatchStore(session)
    waiting = await store.queued(tenant_id)
    quiet = await store.stalled(tenant_id, utcnow() - STALL_AFTER)
    return len(waiting) + len(quiet)
