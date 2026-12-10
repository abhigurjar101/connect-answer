"""The pricing use cases: fee schedules and their versions, pricing an order's items, and
the patient's share estimate.

Who may do it is decided before the call, by the route's permission or by the calling
module (Intake, through its own port). Every call names the organization; a record of
another organization is answered as not found. A version is only ever added: saving a
schedule's lines makes the next version, numbered under a lock on the schedule.

An order is priced on the day it was delivered, else the day it was ordered, else today,
from the schedule of the payer of the contact's primary policy in force that day; the
default schedule answers for self pay and for a code the payer's schedule has no line for.
Every answer says which schedule and version priced it and why that one was chosen.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from uuid import UUID, uuid4

from connect.modules.billing.application.ports import (
    Branches,
    Contacts,
    Coverage,
    EligibilityFacts,
    GovernanceStore,
    ListSource,
    OpenOrders,
    Orders,
    PricingDefaults,
    PricingExtrasStore,
    PricingStore,
    ShareRules,
)
from connect.modules.billing.application.switches import SwitchReader, switches_of
from connect.modules.billing.domain.money import clean_cents, clean_currency
from connect.modules.billing.domain.orders import BillingOrder, OrderLine
from connect.modules.billing.domain.pricing import (
    FeeLine,
    FeeSchedule,
    FeeVersion,
    PriceAsk,
    PricedSchedule,
    Quote,
    Reason,
    RecordSource,
    ScheduleKind,
    ShareEstimate,
    ShareRule,
    check_lines,
    clean_code,
    clean_comments,
    clean_modifiers,
    clean_name,
    clean_note,
    clean_payer_id,
    clean_price_type,
    clean_region,
    clean_schedule_scope,
    line_shares,
    order_of_search,
    patient_share,
    quote,
    share_inputs,
    share_unknown,
    unknown_share,
    version_on,
)
from connect.modules.billing.domain.pricing_extras import (
    MEDICARE_PARTS,
    FeePackage,
    ImportPreview,
    InactivationPreview,
    MedicareAnswer,
    MedicarePart,
    MedicarePeriod,
    PackageItem,
    PackageQuote,
    RowError,
    clean_package,
    clean_state,
    clean_zip,
    fits_order,
    modifier_key,
    package_asks,
    package_quote,
    period_on,
    read_lines,
    read_medicare_rates,
    read_rural_zips,
)
from connect.modules.reference.domain.lists import allows
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_PAGE = 200
PRICE_TYPES = "price_type"
"""The client's list of price types (Intake's), which a line's price type must be on."""


@dataclass(frozen=True, slots=True)
class PricedItem:
    item: OrderLine
    quote: Quote


@dataclass(frozen=True, slots=True)
class IntakeLine:
    """A line as Intake's fee schedule screen shows it: the payer and the line."""

    payer_id: str
    line: FeeLine


class PricingService:
    def __init__(
        self,
        store: PricingStore,
        *,
        orders: Orders | None = None,
        coverage: Coverage | None = None,
        contacts: Contacts | None = None,
        rules: ShareRules | None = None,
        branches: Branches | None = None,
        lists: ListSource | None = None,
        extras: PricingExtrasStore | None = None,
        defaults: PricingDefaults | None = None,
        open_orders: OpenOrders | None = None,
        governance: GovernanceStore | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
        switches: SwitchReader | None = None,
    ) -> None:
        self._store = store
        # Billing's safety switches (wave 3); None: every switch off, as before.
        self._switches = switches
        self._extras = extras
        self._defaults = defaults
        self._open_orders = open_orders
        self._governance = governance
        self._orders = orders
        self._coverage = coverage
        self._contacts = contacts
        self._rules = rules
        self._branches = branches
        self._lists = lists
        self._now = now
        self._new_id = new_id

    def today(self) -> date:
        return self._now().date()

    # ---- schedules -----------------------------------------------------------------------

    async def schedules(
        self,
        tenant_id: UUID,
        *,
        payer_id: str | None = None,
        active_only: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[FeeSchedule], int]:
        return await self._store.schedules(
            tenant_id,
            payer_id=None if payer_id is None else clean_payer_id(payer_id),
            active_only=active_only,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def schedule(self, tenant_id: UUID, schedule_id: UUID) -> FeeSchedule:
        found = await self._store.get_schedule(tenant_id, schedule_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("fee schedule not found")
        return found

    async def add_schedule(
        self,
        tenant_id: UUID,
        by: UUID | None,
        *,
        name: str,
        payer_id: str = "",
        branch_id: UUID | None = None,
        region: str = "",
        currency: str = "",
        source: RecordSource = "person",
        legacy_id: str | None = None,
        kind: ScheduleKind = "standard",
        comments: str = "",
        plan_id: str = "",
        billing_entity_id: str = "",
    ) -> FeeSchedule:
        if branch_id is not None and (
            self._branches is None or not await self._branches.exists(tenant_id, branch_id)
        ):
            raise ValidationError("choose one of the organization's branches")
        area = clean_region(region)
        if branch_id is not None and area:
            raise ValidationError("a schedule is for one branch or one region, not both")
        plan, entity = clean_schedule_scope(
            payer_id=payer_id, plan_id=plan_id, billing_entity_id=billing_entity_id
        )
        if (plan or entity) and area:
            raise ValidationError("a schedule for a plan or a billing entity is not for a region")
        if entity and (plan or branch_id is not None):
            raise ValidationError(
                "a schedule for a billing entity is not also for a plan or branch"
            )
        now = self._now()
        schedule = FeeSchedule(
            id=self._new_id(),
            tenant_id=tenant_id,
            name=clean_name(name),
            created_at=now,
            updated_at=now,
            payer_id=clean_payer_id(payer_id),
            branch_id=branch_id,
            region=area,
            currency=clean_currency(currency),
            created_by=by,
            updated_by=by,
            source=source,
            legacy_id=legacy_id or None,
            kind=kind,
            comments=clean_comments(comments),
            plan_id=plan,
            billing_entity_id=entity,
        )
        await self._store.add_schedule(schedule)
        return schedule

    async def change_schedule(
        self,
        tenant_id: UUID,
        by: UUID,
        schedule_id: UUID,
        *,
        name: str,
        active: bool,
        kind: ScheduleKind | None = None,
        comments: str | None = None,
    ) -> FeeSchedule:
        """`comments` None keeps them as they are."""
        schedule = await self.schedule(tenant_id, schedule_id)
        changed = replace(
            schedule,
            name=clean_name(name),
            active=active,
            kind=kind or schedule.kind,
            comments=schedule.comments if comments is None else clean_comments(comments),
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_schedule(changed)
        return changed

    async def versions(self, tenant_id: UUID, schedule_id: UUID) -> list[FeeVersion]:
        await self.schedule(tenant_id, schedule_id)
        return await self._store.versions(tenant_id, schedule_id)

    async def version(
        self, tenant_id: UUID, schedule_id: UUID, number: int
    ) -> tuple[FeeVersion, list[FeeLine]]:
        found = next(
            (v for v in await self.versions(tenant_id, schedule_id) if v.number == number), None
        )
        if found is None:
            raise NotFoundError("version not found")
        return found, await self._store.lines(tenant_id, found.id)

    async def version_in_force(
        self, tenant_id: UUID, schedule_id: UUID, day: date
    ) -> tuple[FeeVersion | None, list[FeeLine]]:
        found = version_on(await self.versions(tenant_id, schedule_id), day)
        if found is None:
            return None, []
        return found, await self._store.lines(tenant_id, found.id)

    async def _check_price_types(self, tenant_id: UUID, lines: Sequence[FeeLine]) -> None:
        if self._lists is None:
            return
        lists = await self._lists.current(tenant_id)
        for line in lines:
            if line.price_type and not allows(lists, PRICE_TYPES, line.price_type):
                raise ValidationError(f"choose rental or purchase for {line.code} from the list")

    async def add_version(
        self,
        tenant_id: UUID,
        by: UUID | None,
        schedule_id: UUID,
        lines: Sequence[FeeLine],
        *,
        effective_from: date | None = None,
        note: str = "",
        by_module: str = "",
    ) -> tuple[FeeVersion, tuple[FeeLine, ...]]:
        """The schedule's next version, with its whole list of lines. Earlier versions stay
        as they were; charges already made keep the price they were made with."""
        cleaned = check_lines([replace(line, id=self._new_id()) for line in lines])
        await self._check_price_types(tenant_id, cleaned)
        schedule = await self._store.lock_schedule(tenant_id, schedule_id)
        if schedule is None or schedule.tenant_id != tenant_id:
            raise NotFoundError("fee schedule not found")
        numbers = [v.number for v in await self._store.versions(tenant_id, schedule_id)]
        waits = by_module != "loader" and await self._needs_approval(tenant_id)
        version = FeeVersion(
            id=self._new_id(),
            tenant_id=tenant_id,
            schedule_id=schedule_id,
            number=max(numbers, default=0) + 1,
            created_at=self._now(),
            effective_from=effective_from,
            note=clean_note(note),
            created_by=by,
            by_module=by_module,
            needs_approval=waits,
        )
        await self._store.add_version(version, cleaned)
        return version, cleaned

    async def _needs_approval(self, tenant_id: UUID) -> bool:
        """The organization's approval switch (t_0107), off unless someone switched it on.
        Records loaded by staff (`loader`) never wait: they are reconciled at load."""
        if self._governance is None:
            return False
        found = await self._governance.settings(tenant_id)
        return found is not None and found.versions_need_approval

    async def revert_to(
        self,
        tenant_id: UUID,
        by: UUID,
        schedule_id: UUID,
        number: int,
        *,
        effective_from: date | None = None,
        note: str = "",
    ) -> tuple[FeeVersion, tuple[FeeLine, ...]]:
        """An earlier version made current again: its lines saved as the next version.
        Nothing is removed; with the approval switch on, the new version waits like any."""
        version, lines = await self.version(tenant_id, schedule_id, number)
        if version.state == "rejected":
            raise ValidationError("a rejected version is not reverted to")
        return await self.add_version(
            tenant_id,
            by,
            schedule_id,
            lines,
            effective_from=effective_from,
            note=clean_note(note) or f"Reverted to version {version.number}",
        )

    async def _columns(self, tenant_id: UUID, map_id: UUID | None) -> dict[str, str] | None:
        if map_id is None:
            return None
        found = await self._governance.map(tenant_id, map_id) if self._governance else None
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("column map not found")
        return dict(found.columns)

    # ---- pricing -------------------------------------------------------------------------

    def _need_orders(self) -> Orders:
        if self._orders is None:
            raise ValidationError("orders are not connected")
        return self._orders

    async def order(self, tenant_id: UUID, order_id: UUID) -> BillingOrder:
        found = await self._need_orders().order(tenant_id, order_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("order not found")
        return found

    async def payer_of(self, tenant_id: UUID, order: BillingOrder, day: date) -> str:
        """The payer of the contact's primary policy in force on the day; none for self
        pay or when nothing is connected."""
        if order.self_pay or self._coverage is None:
            return ""
        policies = await self._coverage.policies_on(tenant_id, order.contact_id, day)
        return policies[0].payer_id if policies else ""

    async def plan_of(self, tenant_id: UUID, order: BillingOrder, day: date) -> str:
        """The plan number of the contact's primary policy in force on the day (t_0095);
        empty for self pay, when not written or when nothing is connected."""
        if order.self_pay or self._coverage is None:
            return ""
        policies = await self._coverage.policies_on(tenant_id, order.contact_id, day)
        return policies[0].plan_number if policies else ""

    async def _tried(
        self,
        tenant_id: UUID,
        *,
        payer_id: str,
        branch_id: UUID | None,
        region: str,
        day: date,
        plan_id: str = "",
        billing_entity_id: str = "",
    ) -> list[tuple[PricedSchedule, Reason]]:
        order = order_of_search(
            await self._store.all_schedules(tenant_id),
            payer_id=payer_id,
            branch_id=branch_id,
            region=region,
            plan_id=plan_id,
            billing_entity_id=billing_entity_id,
        )
        if not order:
            return []
        versions = await self._store.versions_of(tenant_id, [s.id for s, _r in order])
        tried: list[tuple[PricedSchedule, Reason]] = []
        for schedule, reason in order:
            version = version_on((v for v in versions if v.schedule_id == schedule.id), day)
            if version is None:
                continue
            lines = tuple(await self._store.lines(tenant_id, version.id))
            tried.append((PricedSchedule(schedule, version, lines), reason))
        return tried

    async def price(
        self,
        tenant_id: UUID,
        asks: Sequence[PriceAsk],
        *,
        payer_id: str,
        branch_id: UUID | None = None,
        region: str = "",
        self_pay: bool = False,
        contact_id: UUID | None = None,
        plan_id: str = "",
        billing_entity_id: str = "",
    ) -> list[Quote]:
        """Price each ask from the schedules a lookup tries, for each ask's day. An ask with
        no modifiers takes the organization's default modifier, when it has one. With the
        contact named, a Medicare line's allowed amount comes from the Medicare fee schedule
        for the contact's state and ZIP. A plan or billing entity named also tries the
        schedules narrowed to it first; none named prices exactly as before."""
        quotes: list[Quote] = []
        cache: dict[date, list[tuple[PricedSchedule, Reason]]] = {}
        default_modifier = (
            await self._defaults.default_modifier(tenant_id) if self._defaults else ""
        )
        if default_modifier:
            asks = [a if a.modifiers else replace(a, modifiers=(default_modifier,)) for a in asks]
        for ask in asks:
            if ask.day not in cache:
                cache[ask.day] = await self._tried(
                    tenant_id,
                    payer_id="" if self_pay else payer_id,
                    branch_id=branch_id,
                    region=region,
                    day=ask.day,
                    plan_id="" if self_pay else plan_id,
                    billing_entity_id=billing_entity_id,
                )
            quotes.append(quote(ask, cache[ask.day], self_pay=self_pay))
        if contact_id is not None and any(q.medicare_allowed for q in quotes):
            quotes = await self._medicare_allowed(tenant_id, contact_id, quotes)
        return quotes

    async def _medicare_allowed(
        self, tenant_id: UUID, contact_id: UUID, quotes: list[Quote]
    ) -> list[Quote]:
        if self._contacts is None or self._extras is None:
            return quotes
        state = (await self._contacts.region(tenant_id, contact_id)).strip().upper()
        zip_code = await self._contacts.postal_code(tenant_id, contact_id)
        found: list[Quote] = []
        for item in quotes:
            if item.medicare_allowed and len(state) == 2 and zip_code:
                answer = await self.medicare_rate(
                    tenant_id,
                    code=item.code,
                    modifiers=item.modifiers,
                    state=state,
                    zip_code=zip_code,
                    day=item.day,
                )
                if answer.cents is not None:
                    item = replace(item, allowed_cents=answer.cents, allowed_from="medicare")
            found.append(item)
        return found

    async def quote_order(
        self,
        tenant_id: UUID,
        order_id: UUID,
        *,
        day: date | None = None,
        rental_month: int | None = None,
    ) -> tuple[BillingOrder, str, list[PricedItem]]:
        """Each item of the order priced, with the payer the price was chosen for."""
        order = await self.order(tenant_id, order_id)
        on = day or order.service_day(self.today())
        payer = await self.payer_of(tenant_id, order, on)
        plan = await self.plan_of(tenant_id, order, on) if payer else ""
        region = await self._contacts.region(tenant_id, order.contact_id) if self._contacts else ""
        if rental_month is not None and not 1 <= rental_month <= 99:
            raise ValidationError("a rental month is 1 to 99")
        asks = [
            PriceAsk(
                code=clean_code(item.code),
                day=on,
                price_type=clean_price_type(item.price_type),
                modifiers=clean_modifiers(item.modifiers, item.code),
                rental_month=rental_month,
                quantity=item.quantity,
            )
            for item in order.items
        ]
        quotes = await self.price(
            tenant_id,
            asks,
            payer_id=payer,
            branch_id=order.branch_id,
            region=clean_region(region) if len(region.strip()) == 2 else "",
            self_pay=order.self_pay,
            contact_id=order.contact_id,
            plan_id=plan,
        )
        return order, payer, [PricedItem(i, q) for i, q in zip(order.items, quotes, strict=True)]

    # ---- working with a schedule's lines ---------------------------------------------------

    async def newest_lines(self, tenant_id: UUID, schedule_id: UUID) -> list[FeeLine]:
        versions = await self.versions(tenant_id, schedule_id)
        if not versions:
            return []
        kept = [v for v in versions if v.state != "rejected"]
        if not kept:
            return []
        newest = max(kept, key=lambda v: v.number)
        return await self._store.lines(tenant_id, newest.id)

    async def clone_version(
        self,
        tenant_id: UUID,
        by: UUID,
        schedule_id: UUID,
        number: int,
        *,
        target_schedule_id: UUID,
        effective_from: date | None = None,
        note: str = "",
    ) -> tuple[FeeVersion, tuple[FeeLine, ...]]:
        """A version's lines copied as the next version of another schedule (or the same
        one, to start a new price period from them)."""
        source = await self.schedule(tenant_id, schedule_id)
        version, lines = await self.version(tenant_id, schedule_id, number)
        await self.schedule(tenant_id, target_schedule_id)
        return await self.add_version(
            tenant_id,
            by,
            target_schedule_id,
            lines,
            effective_from=effective_from,
            note=clean_note(note) or f"Copied from {source.name}, version {version.number}",
        )

    async def inactivation_preview(
        self, tenant_id: UUID, schedule_id: UUID, line_ids: Sequence[UUID]
    ) -> InactivationPreview:
        """The newest version's lines that would be taken out, and the open orders with an
        item of one of their codes."""
        lines = await self.newest_lines(tenant_id, schedule_id)
        wanted = set(line_ids)
        chosen = tuple(line for line in lines if line.id in wanted)
        if not chosen or len(chosen) != len(wanted):
            raise ValidationError("choose lines of the schedule's newest version")
        codes = sorted({line.code for line in chosen})
        orders: list[tuple[UUID, str, tuple[str, ...]]] = []
        if self._open_orders is not None:
            for order in await self._open_orders.open_with_codes(tenant_id, codes, limit=500):
                used = tuple(sorted({i.code for i in order.items} & set(codes)))
                orders.append((order.id, order.number, used))
        return InactivationPreview(lines=chosen, orders=tuple(orders))

    async def inactivate_lines(
        self,
        tenant_id: UUID,
        by: UUID,
        schedule_id: UUID,
        line_ids: Sequence[UUID],
        *,
        effective_from: date | None = None,
        note: str = "",
    ) -> tuple[FeeVersion, tuple[FeeLine, ...]]:
        """The next version without the chosen lines. Earlier versions keep them, so a
        charge already made keeps its price."""
        preview = await self.inactivation_preview(tenant_id, schedule_id, line_ids)
        gone = {line.id for line in preview.lines}
        kept = [
            line for line in await self.newest_lines(tenant_id, schedule_id) if line.id not in gone
        ]
        codes = ", ".join(sorted({line.code for line in preview.lines}))
        return await self.add_version(
            tenant_id,
            by,
            schedule_id,
            kept,
            effective_from=effective_from,
            note=clean_note(note) or f"Taken out: {codes}"[:500],
        )

    async def import_preview(
        self,
        tenant_id: UUID,
        schedule_id: UUID,
        text: str,
        *,
        merge: bool,
        map_id: UUID | None = None,
    ) -> ImportPreview:
        """What a spreadsheet would save: its lines (merged into the newest version's when
        asked, a row replacing the line for the same code, price type and modifiers), each
        row's problem, and the codes added, changed and taken out."""
        await self.schedule(tenant_id, schedule_id)
        read, errors = read_lines(text, await self._columns(tenant_id, map_id))
        if not errors:
            try:
                await self._check_price_types(tenant_id, read)
            except ValidationError as problem:
                errors = [RowError(0, str(problem))]
        current = await self.newest_lines(tenant_id, schedule_id)

        def key(line: FeeLine) -> tuple[str, str, tuple[str, ...], date | None]:
            return (line.code, line.price_type, tuple(sorted(line.modifiers)), line.starts_on)

        lines = list(read)
        if merge:
            given = {key(line) for line in read}
            lines = [line for line in current if key(line) not in given] + lines
        before = {key(line): line for line in current}
        after = {key(line): line for line in lines}
        added = sorted({k[0] for k in after if k not in before})
        changed = sorted(
            {
                k[0]
                for k, line in after.items()
                if k in before and replace(before[k], id=line.id) != line
            }
        )
        removed = sorted({k[0] for k in before if k not in after})
        if not errors:
            try:
                lines = list(check_lines(lines))
            except ValidationError as problem:
                errors = [RowError(0, str(problem))]
        return ImportPreview(
            lines=tuple(lines),
            errors=tuple(errors),
            added=tuple(added),
            changed=tuple(changed),
            removed=tuple(removed),
        )

    async def import_lines(
        self,
        tenant_id: UUID,
        by: UUID,
        schedule_id: UUID,
        text: str,
        *,
        merge: bool,
        effective_from: date | None = None,
        note: str = "",
        map_id: UUID | None = None,
    ) -> tuple[FeeVersion, tuple[FeeLine, ...]]:
        """The spreadsheet saved as the schedule's next version; nothing is saved while a
        row has a problem. A saved column map renames the file's columns first."""
        preview = await self.import_preview(
            tenant_id, schedule_id, text, merge=merge, map_id=map_id
        )
        if preview.errors:
            first = preview.errors[0]
            where = f"row {first.row}: " if first.row else ""
            raise ValidationError(
                f"{len(preview.errors)} row(s) have problems; {where}{first.problem}"
            )
        if not preview.lines:
            raise ValidationError("the file has no lines")
        return await self.add_version(
            tenant_id,
            by,
            schedule_id,
            preview.lines,
            effective_from=effective_from,
            note=clean_note(note) or "Imported from a spreadsheet",
        )

    # ---- packages ------------------------------------------------------------------------

    def _need_extras(self) -> PricingExtrasStore:
        if self._extras is None:
            raise ValidationError("packages and Medicare rates are not connected")
        return self._extras

    async def packages(self, tenant_id: UUID, *, active_only: bool = False) -> list[FeePackage]:
        return await self._need_extras().packages(tenant_id, active_only=active_only)

    async def package(self, tenant_id: UUID, package_id: UUID) -> FeePackage:
        found = await self._need_extras().package(tenant_id, package_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("package not found")
        return found

    async def save_package(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        package_id: UUID | None,
        name: str,
        items: Sequence[PackageItem],
        order_type: str = "",
        price_cents: int | None = None,
        active: bool = True,
        note: str = "",
    ) -> FeePackage:
        store = self._need_extras()
        now = self._now()
        before = await self.package(tenant_id, package_id) if package_id else None
        package = clean_package(
            FeePackage(
                id=before.id if before else self._new_id(),
                tenant_id=tenant_id,
                name=name,
                items=tuple(items),
                created_at=before.created_at if before else now,
                updated_at=now,
                order_type=order_type,
                price_cents=price_cents,
                active=active,
                note=note,
                created_by=before.created_by if before else by,
                updated_by=by,
            )
        )
        if await store.name_taken(tenant_id, package.name, package.id):
            raise ValidationError("another package has this name")
        if self._lists is not None:
            lists = await self._lists.current(tenant_id)
            for item in package.items:
                if item.price_type and not allows(lists, PRICE_TYPES, item.price_type):
                    raise ValidationError(f"choose a price type for {item.code} from the list")
        await store.save_package(package)
        return package

    async def quote_package(
        self,
        tenant_id: UUID,
        package_id: UUID,
        *,
        payer_id: str = "",
        day: date | None = None,
        branch_id: UUID | None = None,
    ) -> PackageQuote:
        """The package's items priced for a payer (or self pay) and the package price."""
        package = await self.package(tenant_id, package_id)
        payer = clean_payer_id(payer_id)
        quotes = await self.price(
            tenant_id,
            package_asks(package, day or self.today()),
            payer_id=payer,
            branch_id=branch_id,
            self_pay=not payer,
        )
        return package_quote(package, quotes)

    async def order_packages(self, tenant_id: UUID, order_id: UUID) -> list[PackageQuote]:
        """The active packages an order fits (its type, and every code of the package),
        each priced as the order would be."""
        if self._extras is None:
            return []
        order = await self.order(tenant_id, order_id)
        day = order.service_day(self.today())
        payer = await self.payer_of(tenant_id, order, day)
        found: list[PackageQuote] = []
        for package in await self._extras.packages(tenant_id, active_only=True):
            if fits_order(package, order.order_type, (i.code for i in order.items)):
                quotes = await self.price(
                    tenant_id,
                    package_asks(package, day),
                    payer_id=payer,
                    branch_id=order.branch_id,
                    self_pay=order.self_pay,
                    contact_id=order.contact_id,
                )
                found.append(package_quote(package, quotes))
        return found

    # ---- the Medicare fee schedule ---------------------------------------------------------

    async def medicare_periods(self, tenant_id: UUID) -> list[MedicarePeriod]:
        periods = await self._need_extras().periods(tenant_id)
        return sorted(periods, key=lambda p: p.starts_on, reverse=True)

    async def load_medicare(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        starts_on: date,
        part: MedicarePart,
        text: str,
        file_name: str = "",
        name: str = "",
    ) -> tuple[MedicarePeriod, list[str]]:
        """A public Medicare file, saved as one part of the period it starts: the rates or
        the rural ZIP codes. Loading a part again replaces it. Rows with a problem are
        skipped and reported; a file where every row has one is refused."""
        if part not in MEDICARE_PARTS:
            raise ValidationError("choose the rates or the rural ZIP codes")
        store = self._need_extras()
        rates, zips, problems = [], [], []
        if part == "rates":
            rates, errors = read_medicare_rates(text)
            if not rates:
                raise ValidationError("the file has no rates")
        else:
            zips, errors = read_rural_zips(text)
            if not zips:
                raise ValidationError("the file has no ZIP codes")
        problems = [f"row {e.row}: {e.problem}" for e in errors]
        before = next((p for p in await store.periods(tenant_id) if p.starts_on == starts_on), None)
        now = self._now()
        clean_file = " ".join(file_name.split())[:200]
        period = MedicarePeriod(
            id=before.id if before else self._new_id(),
            tenant_id=tenant_id,
            starts_on=starts_on,
            created_at=before.created_at if before else now,
            name=clean_note(name)[:120]
            or (before.name if before else f"Medicare from {starts_on.isoformat()}"),
            rates=len(rates) if part == "rates" else (before.rates if before else 0),
            rural_zips=len(zips) if part == "rural_zips" else (before.rural_zips if before else 0),
            rates_file=clean_file if part == "rates" else (before.rates_file if before else ""),
            zips_file=clean_file if part == "rural_zips" else (before.zips_file if before else ""),
            created_by=before.created_by if before else by,
            updated_at=now,
        )
        await store.save_period(period, part, rates, zips)
        return period, problems

    async def medicare_rate(
        self,
        tenant_id: UUID,
        *,
        code: str,
        modifiers: Sequence[str] = (),
        state: str,
        zip_code: str,
        day: date | None = None,
    ) -> MedicareAnswer:
        """The Medicare allowed amount for a code in a state and ZIP on a day."""
        store = self._need_extras()
        on = day or self.today()
        clean = clean_code(code)
        mods = modifier_key(clean_modifiers(modifiers, clean))
        area = clean_state(state)
        zip5 = clean_zip(zip_code)
        period = period_on(await store.periods(tenant_id), on)
        if period is None:
            return MedicareAnswer(
                clean,
                mods,
                area,
                zip5,
                False,
                on,
                None,
                why="no Medicare rates are loaded for the day",
            )
        rural = await store.rural(tenant_id, period.id, zip5)
        cents = await store.medicare_rate(tenant_id, period.id, clean, mods, area, rural)
        if cents is None and mods:
            # A code the file prices with no modifier is that price whatever the modifier.
            cents = await store.medicare_rate(tenant_id, period.id, clean, "", area, rural)
        start = period.starts_on.isoformat()
        area_kind = "rural" if rural else "non-rural"
        why = f"the Medicare fee schedule from {start}, {area} {area_kind}"
        if cents is None:
            why = f"the Medicare fee schedule from {start} has no {area} rate for {clean} {mods}"
            why = why.strip()
        return MedicareAnswer(
            clean,
            mods,
            area,
            zip5,
            rural,
            on,
            cents,
            period_id=period.id,
            period_starts=period.starts_on,
            why=why,
        )

    # ---- the patient's share -------------------------------------------------------------

    async def _eligibility(
        self, tenant_id: UUID, contact_id: UUID, result_id: UUID | None, policy_id: UUID | None
    ) -> EligibilityFacts | None:
        if self._coverage is None:
            return None
        if result_id is not None:
            found = await self._coverage.eligibility(tenant_id, result_id)
            if found is None or (found.contact_id not in (None, contact_id)):
                raise NotFoundError("eligibility result not found")
            return found
        return await self._coverage.latest_eligibility(tenant_id, contact_id, policy_id)

    async def estimate_share(
        self,
        tenant_id: UUID,
        by: UUID | None,
        *,
        contact_id: UUID,
        order_id: UUID | None = None,
        eligibility_result_id: UUID | None = None,
        policy_id: UUID | None = None,
        allowed_cents: int | None = None,
        by_module: str = "",
    ) -> ShareEstimate:
        """The patient's share of the allowed amount from the coverage the payer last gave
        (or the result named), by the payer's approved share rules, kept with every input."""
        today = self.today()
        lines: tuple[Quote, ...] = ()
        payer = ""
        if order_id is not None:
            order, payer, priced = await self.quote_order(tenant_id, order_id)
            if order.contact_id != contact_id:
                raise ValidationError("the order is not this contact's")
            lines = tuple(p.quote for p in priced)
            if allowed_cents is None:
                missing = [q.code for q in lines if q.allowed_total_cents is None]
                if missing:
                    raise ValidationError(f"no price for {', '.join(missing)}: give the amount")
                allowed_cents = sum(q.allowed_total_cents or 0 for q in lines)
        if allowed_cents is None:
            raise ValidationError("name an order or give the allowed amount")
        allowed = clean_cents(allowed_cents, "the allowed amount")
        if policy_id is not None and self._coverage is not None:
            policy = await self._coverage.policy(tenant_id, policy_id)
            if policy is None or policy.contact_id != contact_id:
                raise NotFoundError("policy not found")
            payer = policy.payer_id
        facts = await self._eligibility(tenant_id, contact_id, eligibility_result_id, policy_id)
        if facts is not None:
            payer = payer or facts.payer_id
        rule = ShareRule()
        if payer and self._rules is not None:
            rule = await self._rules.rule(tenant_id, payer, today) or rule
        inputs = share_inputs(
            allowed,
            deductible_remaining_cents=facts.deductible_remaining_cents if facts else None,
            coinsurance_percent=facts.coinsurance_percent if facts else None,
            copay_cents=facts.copay_cents if facts else None,
            out_of_pocket_remaining_cents=facts.out_of_pocket_remaining_cents if facts else None,
        )
        # The organization's `deductible_unknown` switch: a missing deductible (or
        # co-insurance the rule uses) makes the share unknown, never zero. Off: as before.
        unknown = ""
        if (await switches_of(self._switches, tenant_id)).deductible_unknown:
            unknown = share_unknown(inputs, rule)
        result = unknown_share(inputs, unknown) if unknown else patient_share(inputs, rule)
        priced = [(q.code, q.allowed_total_cents or 0) for q in lines]
        # Split by line only when the allowed amount is the lines' own.
        split = (
            line_shares(priced, inputs, rule, result)
            if lines and not unknown and sum(cents for _code, cents in priced) == allowed
            else ()
        )
        estimate = ShareEstimate(
            id=self._new_id(),
            tenant_id=tenant_id,
            contact_id=contact_id,
            inputs=inputs,
            rule=rule,
            result=result,
            line_shares=split,
            created_at=self._now(),
            order_id=order_id,
            policy_id=policy_id or (facts.policy_id if facts else None),
            eligibility_result_id=facts.id if facts else None,
            payer_id=payer,
            created_by=by,
            by_module=by_module,
            lines=lines,
        )
        await self._store.add_estimate(estimate)
        return estimate

    async def estimate(self, tenant_id: UUID, estimate_id: UUID) -> ShareEstimate:
        found = await self._store.get_estimate(tenant_id, estimate_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("estimate not found")
        return found

    async def estimates(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[ShareEstimate], int]:
        return await self._store.estimates(
            tenant_id,
            contact_id=contact_id,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    # ---- Intake's fee schedule screen ------------------------------------------------------

    async def _intake_schedules(self, tenant_id: UUID) -> list[FeeSchedule]:
        return [
            s
            for s in await self._store.all_schedules(tenant_id)
            if s.branch_id is None and not s.region and not s.narrowed
        ]

    async def intake_lines(self, tenant_id: UUID) -> list[IntakeLine]:
        """Every line of the newest version of each schedule for no branch and no region,
        as Intake's screen shows them."""
        found: list[IntakeLine] = []
        for schedule in await self._intake_schedules(tenant_id):
            if not schedule.active:
                continue
            versions = await self._store.versions(tenant_id, schedule.id)
            if versions:
                newest = max(versions, key=lambda v: v.number)
                found += [
                    IntakeLine(schedule.payer_id, line)
                    for line in await self._store.lines(tenant_id, newest.id)
                ]
        return found

    async def replace_intake_lines(self, tenant_id: UUID, lines: Sequence[IntakeLine]) -> None:
        """Intake's screen saves its whole list. Each payer whose lines changed gets a new
        version from the beginning; a line saved unchanged keeps what Intake does not show
        (its modifiers, allowed amount and rental months)."""
        by_payer: dict[str, list[FeeLine]] = {}
        for item in lines:
            by_payer.setdefault(clean_payer_id(item.payer_id), []).append(item.line)
        schedules = {s.payer_id: s for s in await self._intake_schedules(tenant_id)}
        for payer in sorted(set(by_payer) | set(schedules)):
            wanted = by_payer.get(payer, [])
            schedule = schedules.get(payer)
            if schedule is None:
                schedule = await self.add_schedule(
                    tenant_id,
                    None,
                    name=f"Payer {payer}" if payer else "Default",
                    payer_id=payer,
                    source="intake",
                )
            versions = await self._store.versions(tenant_id, schedule.id)
            kept: list[FeeLine] = []
            if versions:
                newest = max(versions, key=lambda v: v.number)
                kept = await self._store.lines(tenant_id, newest.id)
            elif not wanted:
                continue
            merged = _carry_over(wanted, kept)
            if merged == kept:
                continue
            if not schedule.active and wanted:
                schedule = replace(schedule, active=True, updated_at=self._now())
                await self._store.save_schedule(schedule)
            await self.add_version(
                tenant_id, None, schedule.id, merged, note="Saved on Intake", by_module="intake"
            )


def _plain(line: FeeLine) -> tuple[object, ...]:
    """A line as Intake's screen sees it."""
    return (
        line.code,
        line.charge_cents,
        line.authorization_required,
        line.starts_on,
        line.ends_on,
        line.max_units,
        line.price_type,
    )


def _carry_over(wanted: Sequence[FeeLine], kept: Sequence[FeeLine]) -> list[FeeLine]:
    """The lines Intake saves, each one that matches a kept line as Intake sees it taking
    that line whole, one for one."""
    left = list(kept)
    merged: list[FeeLine] = []
    for line in wanted:
        shape = _plain(line)
        match = next((k for k in left if _plain(k) == shape), None)
        if match is not None:
            left.remove(match)
            merged.append(match)
        else:
            merged.append(line)
    return merged
