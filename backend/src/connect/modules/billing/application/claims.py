"""The charge and claim use cases: charges from a delivered order, rentals month by month,
claims with their lines, the scrub, and every status move.

This service is the one place a claim's status is written. A move follows the table
`MOVES`, is made under a lock on the claim, and adds a history line. A person moves a
claim only to the statuses in `BY_PERSON`; being made ready runs the scrub (an error
blocks it), submitting needs its own permission, and voiding or correcting makes the claim
that replaces it. Money moves only as ledger rows, written in the same transaction as the
records they belong to.

Who may do it is decided before the call, by the route's permission or by the job. Every
call names the organization; a record of another organization is answered as not found.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Literal, Protocol
from uuid import UUID, uuid4

from connect.modules.billing.application.ports import (
    Authorizations,
    ClaimStore,
    Coverage,
    HcpcsCodes,
    HoldReader,
    HouseChooser,
    Identities,
    OrderMedical,
    PolicyFacts,
    ScrubRules,
    WorkQueue,
)
from connect.modules.billing.application.pricing import PricingService
from connect.modules.billing.application.routing import RouteRecord
from connect.modules.billing.application.switches import SwitchReader, switches_of
from connect.modules.billing.domain.claim_work import (
    ClaimHold,
    TransferDirection,
    held_text,
    spread,
    stops_sending,
)
from connect.modules.billing.domain.claims import (
    BY_PERSON,
    DEFAULT_RENTAL_CAP,
    EDITABLE,
    MOVES,
    SENT,
    BillingSettings,
    Charge,
    ChargeStatus,
    Claim,
    ClaimLine,
    ClaimMove,
    ClaimStatus,
    Frequency,
    LedgerKind,
    LedgerRow,
    Level,
    Party,
    Rental,
    RentalStatus,
    ScrubFinding,
    SubmitHow,
    balance,
    check_move,
    clean_pointers,
    diagnoses_and_pointers,
    rental_due,
    rental_period,
    reversal_of,
    total,
)
from connect.modules.billing.domain.coding import LineCheck
from connect.modules.billing.domain.orders import BillingOrder, OrderLine
from connect.modules.billing.domain.pricing import (
    RENTAL,
    PriceAsk,
    clean_modifiers,
    clean_note,
)
from connect.modules.billing.domain.routing import route_stop_text
from connect.modules.billing.domain.scrub import (
    AuthFacts,
    ScrubFacts,
    Setting,
    blocking,
    chosen,
    clean_check_settings,
    clean_check_wording,
    scrub,
)
from connect.modules.billing.domain.switches import PROOF_MISSING
from connect.modules.reference.domain.hcpcs import rental_rule
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_PAGE = 200
CLAIM_RECORD = "billing_claim"
ORDER_RECORD = "order"
"""How a claim and an order are named as the record of a "Needs you" item."""
CLAIM_REJECTED = "billing_claim_rejected"
CLAIM_DENIED = "billing_claim_denied"
NO_PRICE = "billing_no_price"
"""The kinds of "Needs you" item billing raises."""


@dataclass(frozen=True, slots=True)
class Skipped:
    item_id: UUID
    code: str
    reason: str


@dataclass(frozen=True, slots=True)
class ChargeRun:
    made: tuple[Charge, ...]
    skipped: tuple[Skipped, ...]


@dataclass(frozen=True, slots=True)
class ClaimView:
    claim: Claim
    lines: tuple[ClaimLine, ...]
    balance_cents: int
    """What is still owed on the claim: the sum of its ledger rows."""


@dataclass(frozen=True, slots=True)
class ReadyResult:
    view: ClaimView
    findings: tuple[ScrubFinding, ...]
    moved: bool


class ChargeWatcher(Protocol):
    """Told of the charges a run made (a delivered order's, or a rental's months), after
    they are kept, in the same transaction."""

    async def charges_made(self, charges: Sequence[Charge]) -> None: ...


class ClaimRouting(Protocol):
    """The claim routing matrix (t_0095, `routing.ClaimRouter`): told of a claim made ready,
    it records the route and, for an unknown, expired or conflicting one, adds a route review
    hold. Off (no approved rows) it does nothing."""

    async def route(
        self,
        claim: Claim,
        day: date,
        *,
        by: UUID | None = None,
        by_module: str = "",
        authorization: str = "",
    ) -> object: ...


class ClaimRouteLog(Protocol):
    """The claim's routing decisions and transmissions (wave 3, `routing.ClaimRouter`): the
    newest decision, a send by the decided route (one per idempotency key, attempts
    counted), and the payer's acknowledgement."""

    async def latest(self, tenant_id: UUID, claim_id: UUID) -> RouteRecord | None: ...

    async def sent(self, claim: Claim, how: str, *, by: UUID | None) -> object: ...

    async def answered(self, claim: Claim, state: str, note: str) -> object: ...


class ClaimCoding(Protocol):
    """Claim line narratives and modifier proposals (workstream 15, `coding`). Told of a
    claim made or about to be made ready it refreshes the proposals (applying complete ones
    only in the organization's `auto` mode); the scrub reads each line's state. Off, it
    does nothing and gives None."""

    async def prepare(self, claim: Claim, *, by: UUID | None, by_module: str = "") -> None: ...

    async def scrub_facts(
        self, claim: Claim, lines: Sequence[ClaimLine]
    ) -> Mapping[UUID, LineCheck] | None: ...


class ClaimService:
    def __init__(
        self,
        store: ClaimStore,
        pricing: PricingService,
        *,
        coverage: Coverage | None = None,
        medical: OrderMedical | None = None,
        authorizations: Authorizations | None = None,
        identities: Identities | None = None,
        work: WorkQueue | None = None,
        scrub_rules: ScrubRules | None = None,
        electronic: bool = False,
        chooser: HouseChooser | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
        hcpcs: HcpcsCodes | None = None,
        holds: HoldReader | None = None,
        charge_watchers: Sequence[ChargeWatcher] = (),
        routing: ClaimRouting | None = None,
        coding: ClaimCoding | None = None,
        switches: SwitchReader | None = None,
        route_log: ClaimRouteLog | None = None,
    ) -> None:
        self._store = store
        # Billing's safety switches (wave 3): proof of delivery before a charge or claim,
        # and claims sent only by their recorded route. None or off: as before.
        self._switches = switches
        # The routing decisions and their transmissions (wave 3); None: none are kept.
        self._route_log = route_log
        # Narratives and modifier proposals (workstream 15); None or off: as before.
        self._coding = coding
        # The claim routing matrix (t_0095); None or off: a claim is made ready as before.
        self._routing = routing
        self._pricing = pricing
        # Told of the charges each run made, in the same transaction (integrations' HL7
        # feed of a delivered order's charges).
        self._charge_watchers = tuple(charge_watchers)
        # A claim's holds, kept by the claim work list: one that stops sending keeps a
        # claim from being sent by a person or by the clearinghouse job.
        self._holds = holds
        # CMS's HCPCS codes (P30): an item's pricing indicator sets its rental months.
        # None: the fallback table, then the client's rental cap setting.
        self._hcpcs = hcpcs
        self._coverage = coverage
        self._medical = medical
        self._auths = authorizations
        self._identities = identities
        self._work = work
        self._rules = scrub_rules
        # Whether a clearinghouse is connected: electronic sending is offered only then.
        self._electronic = electronic
        # An organization may choose its own clearinghouse, or claim files sent by hand.
        self._chooser = chooser
        self._now = now
        self._new_id = new_id

    async def sends_electronically(self, tenant_id: UUID) -> bool:
        """Whether a released claim leaves electronically: through the organization's
        connected clearinghouse, or in a claim file a person makes and uploads."""
        if self._chooser is None:
            return self._electronic
        name, house = await self._chooser.house_for(tenant_id)
        return house is not None or name == "files"

    def today(self) -> date:
        return self._now().date()

    async def waits_for_proof(self, order: BillingOrder) -> bool:
        """The organization's `proof_before_claim` switch: a delivered order whose delivery
        has no proof is neither charged nor claimed. Off: never."""
        if order.delivered_on is None or order.delivery_proof:
            return False
        return (await switches_of(self._switches, order.tenant_id)).proof_before_claim

    async def route_stop(self, tenant_id: UUID, claim_id: UUID) -> str:
        """The organization's `route_enforced` switch: why the claim may not go out
        electronically (its newest decision routed it to paper, a portal or an invoice), or
        empty. Off, or no routed decision: empty, as before."""
        if self._route_log is None:
            return ""
        if not (await switches_of(self._switches, tenant_id)).route_enforced:
            return ""
        latest = await self._route_log.latest(tenant_id, claim_id)
        if latest is None or latest.outcome != "routed":
            return ""
        return route_stop_text(latest.route)

    # ---- settings ------------------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> BillingSettings:
        found = await self._store.settings(tenant_id)
        return found or BillingSettings(tenant_id=tenant_id, updated_at=self._now())

    async def save_settings(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        rental_cap_months: int,
        scrub_checks: dict[str, str],
        scrub_words: dict[str, str] | None = None,
    ) -> BillingSettings:
        """`scrub_words` None keeps the organization's wording as it is."""
        if not 0 <= rental_cap_months <= 99:
            raise ValidationError("the rental cap is 0 (none) to 99 months")
        words = (
            clean_check_wording(scrub_words)
            if scrub_words is not None
            else dict((await self.settings(tenant_id)).scrub_words)
        )
        saved = BillingSettings(
            tenant_id=tenant_id,
            updated_at=self._now(),
            rental_cap_months=rental_cap_months,
            scrub=dict(clean_check_settings(scrub_checks)),
            updated_by=by,
            scrub_words=words,
        )
        await self._store.save_settings(saved)
        return saved

    # ---- the ledger ------------------------------------------------------------------------

    def _row(
        self,
        posting_id: UUID,
        kind: LedgerKind,
        party: Party,
        charge: Charge,
        amount: int,
        *,
        claim_id: UUID | None = None,
        claim_line_id: UUID | None = None,
        by: UUID | None = None,
        by_module: str = "",
        note: str = "",
    ) -> LedgerRow:
        return LedgerRow(
            id=self._new_id(),
            tenant_id=charge.tenant_id,
            posting_id=posting_id,
            at=self._now(),
            kind=kind,
            party=party,
            contact_id=charge.contact_id,
            charge_id=charge.id,
            amount_cents=amount,
            currency=charge.currency,
            claim_id=claim_id,
            claim_line_id=claim_line_id,
            by_user=by,
            by_module=by_module,
            note=note,
        )

    async def _unbilled(self, tenant_id: UUID, charge: Charge) -> int:
        rows = await self._store.rows(tenant_id, charge_ids=[charge.id])
        return balance(r for r in rows if r.party == "insurance" and r.claim_id is None)

    async def claim_balance(self, tenant_id: UUID, claim_id: UUID) -> int:
        return balance(await self._store.rows(tenant_id, claim_id=claim_id))

    async def ledger(
        self,
        tenant_id: UUID,
        *,
        claim_id: UUID | None = None,
        charge_id: UUID | None = None,
        contact_id: UUID | None = None,
    ) -> list[LedgerRow]:
        return await self._store.rows(
            tenant_id,
            claim_id=claim_id,
            charge_ids=[charge_id] if charge_id is not None else None,
            contact_id=contact_id,
        )

    # ---- charges ---------------------------------------------------------------------------

    async def charge(self, tenant_id: UUID, charge_id: UUID) -> Charge:
        found = await self._store.get_charge(tenant_id, charge_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("charge not found")
        return found

    async def charges(
        self,
        tenant_id: UUID,
        *,
        order_id: UUID | None = None,
        contact_id: UUID | None = None,
        status: ChargeStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Charge], int]:
        return await self._store.charges(
            tenant_id,
            order_id=order_id,
            contact_id=contact_id,
            status=status,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def _make_charge(
        self,
        order: BillingOrder,
        item: OrderLine,
        *,
        service_from: date,
        service_to: date,
        rental_month: int | None,
        by: UUID | None,
        by_module: str,
    ) -> Charge | Skipped:
        payer = await self._pricing.payer_of(order.tenant_id, order, service_from)
        quote = (
            await self._pricing.price(
                order.tenant_id,
                [
                    PriceAsk(
                        code=item.code,
                        day=service_from,
                        price_type=item.price_type,
                        modifiers=clean_modifiers(item.modifiers, item.code),
                        rental_month=rental_month,
                        quantity=item.quantity,
                    )
                ],
                payer_id=payer,
                branch_id=order.branch_id,
                self_pay=order.self_pay,
                contact_id=order.contact_id,
            )
        )[0]
        if quote.charge_cents is None:
            await self.raise_item(
                order.tenant_id,
                NO_PRICE,
                ORDER_RECORD,
                order.id,
                f"No price for {item.code} on order {order.number}: add it to a fee schedule.",
                {"code": item.code, "item_id": str(item.id)},
            )
            return Skipped(item.id, item.code, f"no price for {item.code}")
        party: Party = "patient" if order.self_pay or not payer else "insurance"
        charge = Charge(
            id=self._new_id(),
            tenant_id=order.tenant_id,
            order_id=order.id,
            order_item_id=item.id,
            contact_id=order.contact_id,
            code=item.code,
            units=item.quantity,
            service_from=service_from,
            service_to=service_to,
            amount_cents=quote.charge_cents * item.quantity,
            party=party,
            created_at=self._now(),
            modifiers=quote.modifiers,
            price_type=quote.price_type,
            rental_month=rental_month,
            allowed_cents=quote.allowed_total_cents if quote.allowed_cents is not None else None,
            currency=quote.currency,
            authorization_required=quote.authorization_required,
            max_units=quote.max_units,
            schedule_id=quote.schedule_id,
            version_id=quote.version_id,
            line_id=quote.line_id,
            price_reason=quote.why,
            by_user=by,
            by_module=by_module,
        )
        if not await self._store.add_charge(charge):
            return Skipped(item.id, item.code, "already charged")
        if charge.amount_cents > 0:
            await self._store.add_rows(
                [
                    self._row(
                        self._new_id(),
                        "charge",
                        party,
                        charge,
                        charge.amount_cents,
                        by=by,
                        by_module=by_module,
                    )
                ]
            )
        return charge

    async def _cap_months(
        self, order: BillingOrder, item: OrderLine, day: date, setting: int
    ) -> int:
        """How many months a rental is charged (P30): the client's fee schedule's last
        rental month for the code when it says one; else the client's own rental cap when
        they changed it from the default 13; else the item's Medicare payment category from
        the HCPCS file (else the fallback table): 13 for a capped rental, 36 for oxygen, no
        cap (0) for frequent and substantial servicing. Any other item keeps the setting."""
        on_schedule = await self._schedule_months(order, item, day)
        if on_schedule is None and setting != DEFAULT_RENTAL_CAP:
            return setting
        found = await self._hcpcs.codes(order.tenant_id, [item.code]) if self._hcpcs else {}
        cms = found.get(item.code)
        rule = rental_rule(
            item.code,
            cms.pricing_indicator if cms is not None else "",
            on_schedule,
        )
        if rule.kind in ("capped", "oxygen") and rule.months:
            return rule.months
        if rule.kind == "no_cap":
            return 0
        return setting

    async def _schedule_months(self, order: BillingOrder, item: OrderLine, day: date) -> int | None:
        """The last rental month the client's fee schedule prices for the code: the payer's
        own schedule over the default, as Intake reads it."""
        payer = await self._pricing.payer_of(order.tenant_id, order, day)
        months: dict[str, int] = {}
        for found in await self._pricing.intake_lines(order.tenant_id):
            line = found.line
            if (
                line.code == item.code
                and line.price_type.strip().upper() == RENTAL
                and line.rental_month_to
                and found.payer_id in ("", payer)
                and line.in_force(day)
            ):
                months[found.payer_id] = max(months.get(found.payer_id, 0), line.rental_month_to)
        return months.get(payer) or months.get("") or None

    async def _rental_months(
        self,
        order: BillingOrder,
        item: OrderLine,
        rental: Rental,
        *,
        by: UUID | None,
        by_module: str,
    ) -> tuple[Rental, list[Charge | Skipped]]:
        """Every rental month due by today, each charged once, until the cap or the end."""
        results: list[Charge | Skipped] = []
        today = self.today()
        while rental_due(rental, today):
            month = rental.next_month()
            begin, end = rental_period(rental.starts_on, month)
            made = await self._make_charge(
                order,
                item,
                service_from=begin,
                service_to=end,
                rental_month=month,
                by=by,
                by_module=by_module,
            )
            results.append(made)
            if isinstance(made, Skipped) and made.reason != "already charged":
                break
            status: RentalStatus = "active"
            if rental.cap_months and month >= rental.cap_months:
                status = "capped"
            rental = replace(rental, months_charged=month, status=status, updated_at=self._now())
            await self._store.save_rental(rental)
        return rental, results

    async def charge_order(
        self, tenant_id: UUID, order_id: UUID, *, by: UUID | None, by_module: str = ""
    ) -> ChargeRun:
        """The charges of a delivered order: each purchase once, each rental month due by
        today. Asked again, it makes only what is missing."""
        order = await self._pricing.order(tenant_id, order_id)
        if order.cancelled:
            raise ConflictError("a cancelled order is not charged")
        if order.delivered_on is None:
            raise ConflictError("the order is not delivered yet")
        if await self.waits_for_proof(order):
            raise ConflictError(PROOF_MISSING)
        settings = await self.settings(tenant_id)
        made: list[Charge] = []
        skipped: list[Skipped] = []
        for item in order.items:
            if item.price_type.strip().upper() == RENTAL:
                rental = await self._store.rental_of_item(tenant_id, item.id)
                if rental is None:
                    now = self._now()
                    rental = Rental(
                        id=self._new_id(),
                        tenant_id=tenant_id,
                        order_id=order.id,
                        order_item_id=item.id,
                        contact_id=order.contact_id,
                        code=item.code,
                        starts_on=order.delivered_on,
                        cap_months=await self._cap_months(
                            order, item, order.delivered_on, settings.rental_cap_months
                        ),
                        created_at=now,
                        updated_at=now,
                    )
                    await self._store.add_rental(rental)
                locked = await self._store.lock_rental(tenant_id, rental.id)
                _rental, results = await self._rental_months(
                    order, item, locked or rental, by=by, by_module=by_module
                )
            else:
                results = [
                    await self._make_charge(
                        order,
                        item,
                        service_from=order.delivered_on,
                        service_to=order.delivered_on,
                        rental_month=None,
                        by=by,
                        by_module=by_module,
                    )
                ]
            for result in results:
                if isinstance(result, Skipped):
                    skipped.append(result)
                else:
                    made.append(result)
        await self._charges_made(made)
        return ChargeRun(tuple(made), tuple(skipped))

    async def _charges_made(self, made: Sequence[Charge]) -> None:
        if made:
            for watcher in self._charge_watchers:
                await watcher.charges_made(tuple(made))

    async def void_charge(self, tenant_id: UUID, by: UUID, charge_id: UUID, reason: str) -> Charge:
        """A charge made by mistake, while no claim bills it and nothing was paid on it:
        its rows are reversed."""
        text = clean_note(reason)
        if not text:
            raise ValidationError("say why the charge is voided")
        found = await self._store.lock_charges(tenant_id, [charge_id])
        if not found:
            raise NotFoundError("charge not found")
        charge = found[0]
        if charge.status != "open":
            raise ConflictError("only a charge no claim bills is voided: void the claim first")
        rows = await self._store.rows(tenant_id, charge_ids=[charge.id])
        if any(r.kind not in ("charge", "unbill", "bill") for r in rows):
            raise ConflictError("money was posted on this charge: it is not voided")
        posting = self._new_id()
        reversals = [
            reversal_of(r, row_id=self._new_id(), posting_id=posting, at=self._now())
            for r in rows
            if r.kind == "charge"
        ]
        await self._store.add_rows([replace(r, by_user=by, note=text) for r in reversals])
        voided = replace(charge, status="void", void_reason=text)
        await self._store.save_charge(voided)
        return voided

    async def add_fee_charge(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID,
        order_id: UUID,
        item_id: UUID,
        code: str,
        amount_cents: int,
        day: date,
        by: UUID | None,
        by_module: str,
        reason: str,
    ) -> Charge | None:
        """A fee billing raises itself (cancellation, late fee, penalty): one patient
        charge, made once per `item_id` (None when it was made already)."""
        if amount_cents < 1:
            raise ValidationError("a fee is above zero")
        charge = Charge(
            id=self._new_id(),
            tenant_id=tenant_id,
            order_id=order_id,
            order_item_id=item_id,
            contact_id=contact_id,
            code=code,
            units=1,
            service_from=day,
            service_to=day,
            amount_cents=amount_cents,
            party="patient",
            created_at=self._now(),
            price_type="fee",
            price_reason=reason[:300],
            by_user=by,
            by_module=by_module,
        )
        if not await self._store.add_charge(charge):
            return None
        await self._store.add_rows(
            [
                self._row(
                    self._new_id(),
                    "charge",
                    "patient",
                    charge,
                    amount_cents,
                    by=by,
                    by_module=by_module,
                    note=reason[:300],
                )
            ]
        )
        return charge

    # ---- rentals ---------------------------------------------------------------------------

    async def rentals(
        self,
        tenant_id: UUID,
        *,
        order_id: UUID | None = None,
        status: RentalStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Rental], int]:
        return await self._store.rentals(
            tenant_id,
            order_id=order_id,
            status=status,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def end_rental(
        self, tenant_id: UUID, by: UUID, rental_id: UUID, *, ends_on: date, reason: str
    ) -> Rental:
        """The rental ended (picked up, bought out, no longer needed): no month starting
        after it is charged."""
        text = clean_note(reason)
        if not text:
            raise ValidationError("say why the rental ends")
        rental = await self._store.lock_rental(tenant_id, rental_id)
        if rental is None or rental.tenant_id != tenant_id:
            raise NotFoundError("rental not found")
        if rental.status == "ended":
            raise ConflictError("the rental has already ended")
        if ends_on < rental.starts_on:
            raise ValidationError("a rental ends on or after the day it started")
        ended = replace(
            rental, status="ended", ends_on=ends_on, end_reason=text, updated_at=self._now()
        )
        await self._store.save_rental(ended)
        return ended

    async def raise_rental_charges(self, tenant_id: UUID) -> int:
        """The job: every active rental's months due by today are charged, and each new
        insurance charge put on a draft claim by the one claim path. Returns how many
        charges were made."""
        made = 0
        found, _total = await self._store.rentals(
            tenant_id, order_id=None, status="active", limit=5000, offset=0
        )
        today = self.today()
        for rental in found:
            if not rental_due(rental, today):
                continue
            order = await self._pricing.order(tenant_id, rental.order_id)
            item = order.item(rental.order_item_id)
            if item is None or order.cancelled:
                continue
            locked = await self._store.lock_rental(tenant_id, rental.id)
            if locked is None:
                continue
            _r, results = await self._rental_months(
                order, item, locked, by=None, by_module="billing"
            )
            charges = [r for r in results if isinstance(r, Charge)]
            made += len(charges)
            await self._charges_made(charges)
            if any(c.party == "insurance" for c in charges) and not await self.waits_for_proof(
                order
            ):
                await self.create_claims(tenant_id, order.id, by=None, by_module="billing")
        return made

    # ---- claims ----------------------------------------------------------------------------

    async def _claim(self, tenant_id: UUID, claim_id: UUID) -> Claim:
        found = await self._store.get_claim(tenant_id, claim_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("claim not found")
        return found

    async def _locked(self, tenant_id: UUID, claim_id: UUID) -> Claim:
        found = await self._store.lock_claim(tenant_id, claim_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("claim not found")
        return found

    async def view(self, tenant_id: UUID, claim_id: UUID) -> ClaimView:
        claim = await self._claim(tenant_id, claim_id)
        return ClaimView(
            claim,
            tuple(await self._store.lines(tenant_id, claim_id)),
            await self.claim_balance(tenant_id, claim_id),
        )

    async def claims(
        self,
        tenant_id: UUID,
        *,
        status: ClaimStatus | None = None,
        contact_id: UUID | None = None,
        order_id: UUID | None = None,
        payer_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Claim], int]:
        return await self._store.claims(
            tenant_id,
            status=status,
            contact_id=contact_id,
            order_id=order_id,
            payer_id=payer_id,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def history(self, tenant_id: UUID, claim_id: UUID) -> list[ClaimMove]:
        await self._claim(tenant_id, claim_id)
        return await self._store.moves(tenant_id, claim_id)

    async def _record(
        self,
        claim: Claim,
        before: ClaimStatus | None,
        *,
        by: UUID | None,
        by_module: str,
        reason: str = "",
    ) -> None:
        await self._store.add_move(
            ClaimMove(
                id=self._new_id(),
                tenant_id=claim.tenant_id,
                claim_id=claim.id,
                from_status=before,
                to_status=claim.status,
                at=self._now(),
                by_user=by,
                by_module=by_module,
                reason=reason,
            )
        )

    async def raise_item(
        self,
        tenant_id: UUID,
        kind: str,
        record_type: str,
        record_id: UUID,
        summary: str,
        details: dict[str, str],
    ) -> None:
        if self._work is not None:
            await self._work.raise_item(
                tenant_id,
                kind=kind,
                record_type=record_type,
                record_id=record_id,
                summary=summary,
                details=details,
            )

    async def _moved(
        self,
        claim: Claim,
        to: ClaimStatus,
        *,
        by: UUID | None,
        by_module: str,
        reason: str,
        **changes: object,
    ) -> Claim:
        """The one place a claim's status is written: by the table, with history."""
        cleaned = check_move(claim.status, to, reason)
        if to == "closed":
            owed = await self.claim_balance(claim.tenant_id, claim.id)
            if owed != 0:
                raise ConflictError("a claim with a balance is not closed: post or write it off")
        now = self._now()
        moved = replace(claim, status=to, status_changed_at=now, updated_at=now, **changes)  # pyright: ignore[reportArgumentType]
        await self._store.save_claim(moved)
        await self._record(moved, claim.status, by=by, by_module=by_module, reason=cleaned)
        if to == "rejected":
            await self.raise_item(
                claim.tenant_id,
                CLAIM_REJECTED,
                CLAIM_RECORD,
                claim.id,
                f"Claim {claim.number} was rejected: fix it and make it ready again.",
                {"reason": cleaned[:200]},
            )
        elif to == "denied":
            await self.raise_item(
                claim.tenant_id,
                CLAIM_DENIED,
                CLAIM_RECORD,
                claim.id,
                f"Claim {claim.number} was denied: appeal, correct or write it off.",
                {"reason": cleaned[:200]},
            )
        return moved

    async def _policy_for(
        self, tenant_id: UUID, contact_id: UUID, day: date, level: Level
    ) -> PolicyFacts | None:
        if self._coverage is None:
            return None
        found = await self._coverage.policies_on(tenant_id, contact_id, day)
        if level == "P":
            return next((p for p in found if p.level in ("P", "W")), None)
        return next((p for p in found if p.level == level), None)

    async def _auth_facts(self, tenant_id: UUID, order_id: UUID) -> list[AuthFacts]:
        return await self._auths.of_order(tenant_id, order_id) if self._auths else []

    async def _build(
        self,
        order: BillingOrder,
        charges: Sequence[Charge],
        *,
        level: Level,
        policy: PolicyFacts | None,
        status: ClaimStatus,
        frequency: Frequency = "original",
        original: Claim | None = None,
        primary: Claim | None = None,
        by: UUID | None,
        by_module: str,
    ) -> tuple[Claim, list[ClaimLine]]:
        tenant_id = order.tenant_id
        medical = await self._medical.diagnoses(tenant_id, order.id) if self._medical else {}
        diagnoses, pointers = diagnoses_and_pointers(
            (c.order_item_id, medical.get(c.order_item_id, ())) for c in charges
        )
        identity = (
            await self._identities.identity(tenant_id, order.branch_id)
            if self._identities
            else None
        )
        auths = await self._auth_facts(tenant_id, order.id)
        claim_id = self._new_id()
        lines: list[ClaimLine] = []
        for number, charge in enumerate(charges, start=1):
            auth = next((a for a in auths if a.covers(charge.code, charge.service_from)), None)
            lines.append(
                ClaimLine(
                    id=self._new_id(),
                    claim_id=claim_id,
                    number=number,
                    charge_id=charge.id,
                    code=charge.code,
                    units=charge.units,
                    service_from=charge.service_from,
                    service_to=charge.service_to,
                    amount_cents=charge.amount_cents,
                    modifiers=charge.modifiers,
                    rental_month=charge.rental_month,
                    authorization_id=auth.id if auth else None,
                    authorization_number=auth.number if auth else "",
                    diagnosis_pointers=pointers.get(charge.order_item_id, ()),
                )
            )
        now = self._now()
        claim = Claim(
            id=claim_id,
            tenant_id=tenant_id,
            number=await self._store.next_number(tenant_id),
            contact_id=order.contact_id,
            order_id=order.id,
            status=status,
            created_at=now,
            updated_at=now,
            level=level,
            payer_id=policy.payer_id if policy else (original.payer_id if original else ""),
            policy_id=policy.id if policy else (original.policy_id if original else None),
            frequency=frequency,
            billing_branch_id=identity.branch_id if identity else None,
            billing_name=identity.name if identity else "",
            billing_npi=identity.npi if identity else "",
            prescriber_name=order.prescriber_name,
            prescriber_npi=order.prescriber_npi,
            referring_name=order.referring_name,
            referring_npi=order.referring_npi,
            contract_id=order.contract_id,
            diagnoses=diagnoses,
            total_cents=total(lines),
            currency=charges[0].currency if charges else "USD",
            original_claim_id=original.id if original else None,
            primary_claim_id=primary.id if primary else None,
            status_changed_at=now,
            created_by=by,
            by_module=by_module,
        )
        await self._store.add_claim(claim, lines)
        await self._record(claim, None, by=by, by_module=by_module)
        return claim, lines

    async def create_claims(
        self, tenant_id: UUID, order_id: UUID, *, by: UUID | None, by_module: str = ""
    ) -> list[Claim]:
        """The one claim path: the order's insurance charges that no live claim bills, on a
        draft claim to the primary payer in force on their service day, one claim per
        policy and service period. Asked again, it makes nothing new."""
        order = await self._pricing.order(tenant_id, order_id)
        if await self.waits_for_proof(order):
            raise ConflictError(PROOF_MISSING)
        found, _total = await self._store.charges(
            tenant_id, order_id=order_id, contact_id=None, status="open", limit=5000, offset=0
        )
        open_ids = [c.id for c in found if c.party == "insurance"]
        charges = await self._store.lock_charges(tenant_id, open_ids)
        billed = {
            line.charge_id
            for _c, line in await self._store.live_claims_of_charges(tenant_id, open_ids)
        }
        groups: dict[tuple[UUID, date], tuple[PolicyFacts, list[Charge]]] = {}
        for charge in charges:
            if charge.status != "open" or charge.id in billed:
                continue
            policy = await self._policy_for(tenant_id, order.contact_id, charge.service_from, "P")
            if policy is None:
                continue
            key = (policy.id, charge.service_from)
            groups.setdefault(key, (policy, []))[1].append(charge)
        made: list[Claim] = []
        for policy, group in groups.values():
            claim, lines = await self._build(
                order,
                group,
                level="W" if policy.level == "W" else "P",
                policy=policy,
                status="draft",
                by=by,
                by_module=by_module,
            )
            posting = self._new_id()
            rows: list[LedgerRow] = []
            for charge, line in zip(group, lines, strict=True):
                owed = await self._unbilled(tenant_id, charge)
                if owed:
                    rows.append(self._row(posting, "bill", "insurance", charge, -owed, by=by))
                    rows.append(
                        self._row(
                            posting,
                            "bill",
                            "insurance",
                            charge,
                            owed,
                            claim_id=claim.id,
                            claim_line_id=line.id,
                            by=by,
                            by_module=by_module,
                        )
                    )
                await self._store.save_charge(replace(charge, status="billed"))
            if rows:
                await self._store.add_rows(rows)
            if self._coding is not None:
                await self._coding.prepare(claim, by=by, by_module=by_module)
            made.append(claim)
        return made

    async def change_line(
        self,
        tenant_id: UUID,
        by: UUID,
        claim_id: UUID,
        line_id: UUID,
        *,
        modifiers: Sequence[str],
        diagnosis_pointers: Sequence[int],
        authorization_id: UUID | None,
        authorization_number: str,
    ) -> ClaimView:
        """A draft claim's line: its modifiers, the diagnoses it points to and its
        authorization. Amounts and dates come from the charge and do not change here."""
        claim = await self._locked(tenant_id, claim_id)
        if claim.status not in EDITABLE:
            raise ConflictError("only a draft claim's lines change: move it back to draft")
        line = next(
            (x for x in await self._store.lines(tenant_id, claim_id) if x.id == line_id), None
        )
        if line is None:
            raise NotFoundError("claim line not found")
        if authorization_id is not None and not any(
            a.id == authorization_id for a in await self._auth_facts(tenant_id, claim.order_id)
        ):
            raise ValidationError("choose one of the order's authorizations")
        changed = replace(
            line,
            modifiers=clean_modifiers(modifiers, line.code),
            diagnosis_pointers=clean_pointers(diagnosis_pointers, len(claim.diagnoses)),
            authorization_id=authorization_id,
            authorization_number=" ".join(authorization_number.split())[:50],
        )
        await self._store.save_line(changed)
        await self._store.save_claim(replace(claim, updated_at=self._now(), findings=()))
        return await self.view(tenant_id, claim_id)

    # ---- the scrub -------------------------------------------------------------------------

    async def _facts(self, claim: Claim, lines: Sequence[ClaimLine]) -> ScrubFacts:
        tenant_id = claim.tenant_id
        today = self.today()
        days = [d for line in lines for d in (line.service_from, line.service_to)]
        policy = (
            await self._coverage.policy(tenant_id, claim.policy_id)
            if self._coverage is not None and claim.policy_id is not None
            else None
        )
        in_force: bool | None = None
        if claim.policy_id is not None:
            in_force = (
                policy is not None
                and policy.active
                and all(
                    (not policy.starts or policy.starts <= d.isoformat())
                    and (not policy.ends or policy.ends >= d.isoformat())
                    for d in days
                )
            )
        charges = {
            c.id: c for c in await self._store.lock_charges(tenant_id, [x.charge_id for x in lines])
        }
        elsewhere = {
            (line.code, tuple(sorted(line.modifiers)), line.service_from, line.service_to)
            for other, line in await self._store.live_claims_of_charges(tenant_id, list(charges))
            if other.id != claim.id
            and other.level == claim.level
            and other.id not in (claim.original_claim_id, claim.primary_claim_id)
        }
        identity = (
            await self._identities.identity(tenant_id, claim.billing_branch_id)
            if self._identities
            else None
        )
        missing = (
            await self._medical.paperwork_missing(tenant_id, claim.order_id, today)
            if self._medical
            else None
        )
        return ScrubFacts(
            today=today,
            policy_in_force=in_force,
            member_id_given=policy.member_id_given if policy else False,
            subscriber_given=policy.subscriber_given if policy else True,
            branch=identity,
            authorizations=tuple(await self._auth_facts(tenant_id, claim.order_id)),
            needs_authorization=frozenset(
                line.id
                for line in lines
                if charges.get(line.charge_id) is not None
                and charges[line.charge_id].authorization_required
            ),
            max_units={
                line.id: charges[line.charge_id].max_units
                for line in lines
                if line.charge_id in charges
            },
            price_types={
                line.id: charges[line.charge_id].price_type
                for line in lines
                if line.charge_id in charges
            },
            paperwork_missing=missing,
            elsewhere=frozenset(elsewhere),
            coding=(
                await self._coding.scrub_facts(claim, lines) if self._coding is not None else None
            ),
        )

    async def _settings_for(self, claim: Claim) -> dict[str, Setting]:
        client = (await self.settings(claim.tenant_id)).scrub
        payer = (
            await self._rules.checks(claim.tenant_id, claim.payer_id, self.today())
            if self._rules is not None and claim.payer_id
            else None
        )
        return chosen(client, payer)

    async def _scrubbed(self, claim: Claim) -> tuple[Claim, tuple[ScrubFinding, ...]]:
        lines = await self._store.lines(claim.tenant_id, claim.id)
        findings = scrub(
            claim,
            lines,
            await self._facts(claim, lines),
            await self._settings_for(claim),
            (await self.settings(claim.tenant_id)).scrub_words,
        )
        kept = replace(claim, findings=findings, scrubbed_at=self._now())
        await self._store.save_claim(kept)
        return kept, findings

    async def scrub(self, tenant_id: UUID, claim_id: UUID) -> tuple[ScrubFinding, ...]:
        claim = await self._locked(tenant_id, claim_id)
        _claim, findings = await self._scrubbed(claim)
        return findings

    async def mark_ready(
        self, tenant_id: UUID, by: UUID | None, claim_id: UUID, *, by_module: str = ""
    ) -> ReadyResult:
        """A draft or rejected claim, scrubbed: with no error it is ready to send; with an
        error it stays as it was, with the findings kept."""
        claim = await self._locked(tenant_id, claim_id)
        if claim.status not in ("draft", "rejected"):
            raise ConflictError("only a draft or rejected claim is made ready")
        if self._coding is not None:
            await self._coding.prepare(claim, by=by, by_module=by_module)
            claim = await self._locked(tenant_id, claim_id)
        claim, findings = await self._scrubbed(claim)
        moved = not blocking(findings)
        if moved:
            claim = await self._moved(claim, "ready", by=by, by_module=by_module, reason="")
            if self._routing is not None:
                lines = await self._store.lines(tenant_id, claim.id)
                day = min((line.service_from for line in lines), default=self.today())
                numbers = sorted({x.authorization_number for x in lines if x.authorization_number})
                await self._routing.route(
                    claim, day, by=by, by_module=by_module, authorization=", ".join(numbers)
                )
        return ReadyResult(await self.view(tenant_id, claim.id), findings, moved)

    async def _use_units(self, claim: Claim, by: UUID, *, give_back: bool) -> None:
        if self._auths is None:
            return
        for line in await self._store.lines(claim.tenant_id, claim.id):
            if line.authorization_id is None or line.units_used == (not give_back):
                continue
            await self._auths.use_units(
                claim.tenant_id,
                by,
                line.authorization_id,
                line.code,
                -line.units if give_back else line.units,
            )
            await self._store.save_line(replace(line, units_used=not give_back))

    async def submit(
        self, tenant_id: UUID, by: UUID, claim_id: UUID, *, how: SubmitHow
    ) -> ClaimView:
        """A ready claim sent: on paper or through the payer's portal by a person, now; the
        units it bills are counted on its authorizations. Electronic sending needs a
        clearinghouse."""
        claim = await self._locked(tenant_id, claim_id)
        if claim.status != "ready":
            raise ConflictError("only a ready claim is sent")
        held = await self.held(tenant_id, claim_id)
        if held:
            raise ConflictError(f"the claim is on hold ({held_text(held)}): release it first")
        if how == "electronic":
            stop = await self.route_stop(tenant_id, claim_id)
            if stop:
                raise ConflictError(stop)
        claim, findings = await self._scrubbed(claim)
        if blocking(findings):
            raise ConflictError("the claim no longer passes its checks: scrub it again")
        if how == "electronic":
            if not await self.sends_electronically(tenant_id):
                raise ValidationError(
                    "no clearinghouse is connected: send it on paper or through the payer's portal"
                )
            if claim.queued_at is not None:
                raise ConflictError("the claim is already released for sending")
            await self._store.save_claim(
                replace(claim, queued_at=self._now(), submitted_by=by, updated_at=self._now())
            )
            if self._route_log is not None:
                await self._route_log.sent(claim, how, by=by)
            return await self.view(tenant_id, claim_id)
        await self._use_units(claim, by, give_back=False)
        if self._route_log is not None:
            await self._route_log.sent(claim, how, by=by)
        now = self._now()
        await self._moved(
            claim,
            "submitted",
            by=by,
            by_module="",
            reason="",
            submitted_at=now,
            submitted_how=how,
            submitted_by=by,
        )
        return await self.view(tenant_id, claim_id)

    async def move(
        self,
        tenant_id: UUID,
        by: UUID | None,
        claim_id: UUID,
        to: ClaimStatus,
        *,
        reason: str = "",
        by_module: str = "",
    ) -> ClaimView:
        """A person's move, as a paper or portal claim's answer comes by mail."""
        if to not in BY_PERSON:
            raise ConflictError("that status has its own step: ready, submit, void or correct")
        claim = await self._locked(tenant_id, claim_id)
        await self._moved(claim, to, by=by, by_module=by_module, reason=reason)
        return await self.view(tenant_id, claim_id)

    async def _transfer(
        self,
        tenant_id: UUID,
        source: Claim,
        target: Claim | None,
        target_lines: Sequence[ClaimLine],
        *,
        kind: LedgerKind,
        by: UUID | None,
    ) -> None:
        """What is owed on `source`, charge by charge, moved to `target` (or back to not
        billed)."""
        rows = await self._store.rows(tenant_id, claim_id=source.id)
        by_charge: dict[UUID, int] = {}
        for row in rows:
            if row.charge_id is not None:
                by_charge[row.charge_id] = by_charge.get(row.charge_id, 0) + row.amount_cents
        charges = {c.id: c for c in await self._store.lock_charges(tenant_id, list(by_charge))}
        posting = self._new_id()
        moved: list[LedgerRow] = []
        for charge_id, owed in by_charge.items():
            charge = charges.get(charge_id)
            if charge is None or not owed:
                continue
            line = next((x for x in target_lines if x.charge_id == charge_id), None)
            moved.append(
                self._row(posting, kind, "insurance", charge, -owed, claim_id=source.id, by=by)
            )
            moved.append(
                self._row(
                    posting,
                    kind,
                    "insurance",
                    charge,
                    owed,
                    claim_id=target.id if target else None,
                    claim_line_id=line.id if line else None,
                    by=by,
                )
            )
        if moved:
            await self._store.add_rows(moved)

    async def _copy(
        self,
        claim: Claim,
        *,
        frequency: Frequency,
        status: ClaimStatus,
        by: UUID,
    ) -> tuple[Claim, list[ClaimLine]]:
        order = await self._pricing.order(claim.tenant_id, claim.order_id)
        old = await self._store.lines(claim.tenant_id, claim.id)
        charges = {
            c.id: c
            for c in await self._store.lock_charges(claim.tenant_id, [x.charge_id for x in old])
        }
        policy = (
            await self._coverage.policy(claim.tenant_id, claim.policy_id)
            if self._coverage is not None and claim.policy_id is not None
            else None
        )
        made, lines = await self._build(
            order,
            [charges[x.charge_id] for x in old if x.charge_id in charges],
            level=claim.level,
            policy=policy,
            status=status,
            frequency=frequency,
            original=claim,
            by=by,
            by_module="",
        )
        # The new claim keeps what a person set on the old lines.
        kept: list[ClaimLine] = []
        for line, before in zip(lines, old, strict=False):
            again = replace(
                line,
                modifiers=before.modifiers,
                diagnosis_pointers=before.diagnosis_pointers,
                authorization_id=before.authorization_id,
                authorization_number=before.authorization_number,
            )
            await self._store.save_line(again)
            kept.append(again)
        if claim.primary_claim_id is not None:
            made = replace(made, primary_claim_id=claim.primary_claim_id)
            await self._store.save_claim(made)
        return made, kept

    async def void(
        self, tenant_id: UUID, by: UUID, claim_id: UUID, *, reason: str
    ) -> tuple[ClaimView, ClaimView | None]:
        """A claim voided. One the payer never had is simply void; one it had is followed
        by a void claim to send, naming it. What is owed goes back to not billed, the
        units go back to the authorizations, and its charges may be billed again."""
        claim = await self._locked(tenant_id, claim_id)
        check_move(claim.status, "void", reason)
        if claim.status == "submitted":
            raise ConflictError("wait for the payer's answer before voiding a sent claim")
        notice: Claim | None = None
        if claim.status in SENT:
            notice, _lines = await self._copy(claim, frequency="void", status="ready", by=by)
        await self._transfer(tenant_id, claim, None, (), kind="unbill", by=by)
        await self._use_units(claim, by, give_back=True)
        await self._moved(claim, "void", by=by, by_module="", reason=reason)
        lines = await self._store.lines(tenant_id, claim.id)
        for charge in await self._store.lock_charges(tenant_id, [x.charge_id for x in lines]):
            if charge.status == "billed":
                await self._store.save_charge(replace(charge, status="open"))
        return (
            await self.view(tenant_id, claim.id),
            await self.view(tenant_id, notice.id) if notice else None,
        )

    async def correct(self, tenant_id: UUID, by: UUID, claim_id: UUID, *, reason: str) -> ClaimView:
        """A claim the payer had, replaced by a corrected one naming it, as a draft with the
        same charges. What is owed moves to the corrected claim; the units go back until it
        is sent."""
        claim = await self._locked(tenant_id, claim_id)
        check_move(claim.status, "corrected", reason)
        made, lines = await self._copy(claim, frequency="corrected", status="draft", by=by)
        await self._transfer(tenant_id, claim, made, lines, kind="bill", by=by)
        await self._use_units(claim, by, give_back=True)
        await self._moved(claim, "corrected", by=by, by_module="", reason=reason)
        return await self.view(tenant_id, made.id)

    async def create_secondary(
        self, tenant_id: UUID, by: UUID | None, primary_id: UUID, *, by_module: str = ""
    ) -> ClaimView:
        """After the primary payer paid: a draft claim to the next policy in force, for the
        same charges, taking what is left to the patient on them."""
        primary = await self._locked(tenant_id, primary_id)
        if primary.status not in ("paid", "partly_paid", "closed"):
            raise ConflictError("a secondary claim follows a primary claim the payer paid")
        if primary.frequency == "void":
            raise ConflictError("a void claim has no secondary claim")
        nxt: Level | None = {"P": "S", "W": "S", "S": "T"}.get(primary.level)  # pyright: ignore[reportAssignmentType]
        if nxt is None:
            raise ConflictError("there is no payer after the tertiary one")
        if any(c.live for c in await self._store.secondaries(tenant_id, primary.id)):
            raise ConflictError("the claim already has a secondary claim")
        old = await self._store.lines(tenant_id, primary.id)
        if not old:
            raise ConflictError("the claim has no line")
        policy = await self._policy_for(tenant_id, primary.contact_id, old[0].service_from, nxt)
        if policy is None:
            raise ConflictError("the contact has no next policy in force on the service day")
        order = await self._pricing.order(tenant_id, primary.order_id)
        charges = await self._store.lock_charges(tenant_id, [x.charge_id for x in old])
        claim, lines = await self._build(
            order,
            charges,
            level=nxt,
            policy=policy,
            status="draft",
            primary=primary,
            by=by,
            by_module=by_module,
        )
        posting = self._new_id()
        rows: list[LedgerRow] = []
        for charge, line in zip(charges, lines, strict=False):
            mine = await self._store.rows(tenant_id, charge_ids=[charge.id])
            left = balance(r for r in mine if r.party == "patient")
            if left > 0:
                rows.append(self._row(posting, "to_secondary", "patient", charge, -left, by=by))
                rows.append(
                    self._row(
                        posting,
                        "to_secondary",
                        "insurance",
                        charge,
                        left,
                        claim_id=claim.id,
                        claim_line_id=line.id,
                        by=by,
                        by_module=by_module,
                    )
                )
        if rows:
            await self._store.add_rows(rows)
        return await self.view(tenant_id, claim.id)

    # ---- the clearinghouse and remittances (step 3) --------------------------------------

    async def mark_sent(self, tenant_id: UUID, claim_id: UUID) -> Claim:
        """A released claim the clearinghouse took: submitted, its units counted on its
        authorizations for the person who released it."""
        claim = await self._locked(tenant_id, claim_id)
        if claim.status != "ready" or claim.queued_at is None:
            raise ConflictError("only a released ready claim is sent")
        if claim.submitted_by is not None:
            await self._use_units(claim, claim.submitted_by, give_back=False)
        return await self._moved(
            claim,
            "submitted",
            by=claim.submitted_by,
            by_module="billing",
            reason="sent through the clearinghouse",
            submitted_at=self._now(),
            submitted_how="electronic",
            queued_at=None,
        )

    async def acknowledge(
        self,
        tenant_id: UUID,
        claim_id: UUID,
        state: Literal["accepted", "rejected"],
        *,
        payer_claim_number: str,
        message: str,
    ) -> Claim:
        claim = await self._locked(tenant_id, claim_id)
        moved = await self._moved(
            claim,
            state,
            by=None,
            by_module="billing",
            reason=message[:500],
            payer_claim_number=payer_claim_number[:60] or claim.payer_claim_number,
        )
        if self._route_log is not None:
            await self._route_log.answered(moved, state, message)
        return moved

    async def _settle_replaced(self, claim: Claim, owed: int) -> None:
        """What a remittance left on a voided or corrected claim goes where its charges are
        billed now: back to not billed, or onto the corrected claim."""
        if not owed:
            return
        if claim.status == "void":
            await self._transfer(claim.tenant_id, claim, None, (), kind="unbill", by=None)
            lines = await self._store.lines(claim.tenant_id, claim.id)
            for charge in await self._store.lock_charges(
                claim.tenant_id, [x.charge_id for x in lines]
            ):
                if charge.status == "billed":
                    await self._store.save_charge(replace(charge, status="open"))
            return
        replacement = next(
            (c for c in await self._store.replaced_by(claim.tenant_id, claim.id) if c.live), None
        )
        if replacement is not None:
            await self._transfer(
                claim.tenant_id,
                claim,
                replacement,
                await self._store.lines(claim.tenant_id, replacement.id),
                kind="bill",
                by=None,
            )

    async def after_remittance(
        self,
        tenant_id: UUID,
        claim_id: UUID,
        *,
        all_denied: bool,
        some_denied: bool,
        reasons: str,
    ) -> Claim:
        """After a remittance was posted on a claim: paid when nothing is owed, denied when
        every line was refused, else partly paid; then a secondary claim when the patient
        is left a share and has a next policy."""
        claim = await self._locked(tenant_id, claim_id)
        owed = await self.claim_balance(tenant_id, claim.id)
        if claim.status in ("void", "corrected"):
            await self._settle_replaced(claim, owed)
            return claim
        if claim.status == "submitted":
            claim = await self._moved(
                claim, "accepted", by=None, by_module="billing", reason="the payer's remittance"
            )
        target: ClaimStatus = "denied" if all_denied else "paid" if owed <= 0 else "partly_paid"
        if target != claim.status and target in MOVES[claim.status]:
            claim = await self._moved(
                claim,
                target,
                by=None,
                by_module="billing",
                reason=reasons
                or ("denied by the payer" if some_denied else "the payer's remittance"),
            )
        if claim.status in ("paid", "partly_paid") and claim.frequency != "void":
            lines = await self._store.lines(tenant_id, claim.id)
            rows = await self._store.rows(tenant_id, charge_ids=[x.charge_id for x in lines])
            if balance(r for r in rows if r.party == "patient") > 0:
                # No next policy in force: the patient's share stays the patient's.
                with contextlib.suppress(ConflictError):
                    await self.create_secondary(tenant_id, None, claim.id, by_module="billing")
        return claim

    async def write_off(
        self, tenant_id: UUID, by: UUID, claim_id: UUID, amount_cents: int, *, reason: str
    ) -> ClaimView:
        """What is left on a claim, written off line by line, never more than is owed."""
        text = clean_note(reason)
        if not text:
            raise ValidationError("say why it is written off")
        claim = await self._locked(tenant_id, claim_id)
        if not claim.live:
            raise ConflictError("a void or corrected claim is not written off")
        rows = await self._store.rows(tenant_id, claim_id=claim.id)
        owed = balance(rows)
        if amount_cents <= 0 or amount_cents > owed:
            raise ValidationError("write off more than nothing and no more than is owed")
        lines = await self._store.lines(tenant_id, claim.id)
        charges = {
            c.id: c for c in await self._store.lock_charges(tenant_id, [x.charge_id for x in lines])
        }
        posting = self._new_id()
        left = amount_cents
        written: list[LedgerRow] = []
        for line in lines:
            if left <= 0:
                break
            line_owed = balance(r for r in rows if r.claim_line_id == line.id)
            take = min(left, line_owed)
            charge = charges.get(line.charge_id)
            if take <= 0 or charge is None:
                continue
            written.append(
                self._row(
                    posting,
                    "write_off",
                    "insurance",
                    charge,
                    -take,
                    claim_id=claim.id,
                    claim_line_id=line.id,
                    by=by,
                    note=text,
                )
            )
            left -= take
        if left > 0:
            raise ConflictError("the lines do not owe that much: post the remittance first")
        await self._store.add_rows(written)
        return await self.view(tenant_id, claim.id)

    # ---- working a claim's balance ---------------------------------------------------------

    async def held(self, tenant_id: UUID, claim_id: UUID) -> tuple[ClaimHold, ...]:
        """The claim's open holds that stop it from being sent."""
        if self._holds is None:
            return ()
        return stops_sending(await self._holds.holds(tenant_id, claim_id))

    async def _bill_rows(
        self,
        tenant_id: UUID,
        claim: Claim,
        charges: Sequence[Charge],
        lines: Sequence[ClaimLine],
        *,
        by: UUID | None,
    ) -> None:
        posting = self._new_id()
        rows: list[LedgerRow] = []
        for charge, line in zip(charges, lines, strict=True):
            owed = await self._unbilled(tenant_id, charge)
            if owed:
                rows.append(self._row(posting, "bill", "insurance", charge, -owed, by=by))
                rows.append(
                    self._row(
                        posting,
                        "bill",
                        "insurance",
                        charge,
                        owed,
                        claim_id=claim.id,
                        claim_line_id=line.id,
                        by=by,
                    )
                )
            await self._store.save_charge(replace(charge, status="billed"))
        if rows:
            await self._store.add_rows(rows)

    async def change_payer(
        self, tenant_id: UUID, by: UUID, claim_id: UUID, policy_id: UUID, *, reason: str
    ) -> ClaimView:
        """Bill the claim's charges to another of the patient's policies ("flip"). A claim
        the payer has not had changes payer and policy in place and goes back to draft to
        be scrubbed again; a claim the payer had is voided and a new draft claim to the
        new policy is made for the same charges. Returns the claim that bills them now."""
        text = clean_note(reason)
        if not text:
            raise ValidationError("say why the payer changes")
        claim = await self._locked(tenant_id, claim_id)
        if not claim.live:
            raise ConflictError("a void or corrected claim does not change payer")
        if claim.frequency != "original":
            raise ConflictError("only an original claim changes payer: void this one instead")
        if claim.policy_id == policy_id:
            raise ConflictError("the claim is already billed to that policy")
        policy = await self._coverage.policy(tenant_id, policy_id) if self._coverage else None
        if policy is None or policy.contact_id != claim.contact_id or not policy.active:
            raise ValidationError("choose one of the patient's active policies")
        level: Level = policy.level if policy.level in ("P", "S", "T", "W") else claim.level  # pyright: ignore[reportAssignmentType]
        if claim.status in ("draft", "ready", "rejected"):
            if claim.queued_at is not None:
                raise ConflictError("the claim is released for sending: wait for it to go out")
            changed = replace(
                claim,
                payer_id=policy.payer_id,
                policy_id=policy.id,
                level=level,
                findings=(),
                scrubbed_at=None,
                updated_at=self._now(),
            )
            await self._store.save_claim(changed)
            if changed.status == "ready":
                await self._moved(
                    changed, "draft", by=by, by_module="", reason=f"payer changed: {text}"
                )
            return await self.view(tenant_id, claim.id)
        if claim.status == "submitted":
            raise ConflictError("wait for the payer's answer before changing a sent claim's payer")
        lines = await self._store.lines(tenant_id, claim.id)
        await self.void(tenant_id, by, claim.id, reason=f"payer changed: {text}")
        order = await self._pricing.order(tenant_id, claim.order_id)
        charges = [
            c
            for c in await self._store.lock_charges(tenant_id, [x.charge_id for x in lines])
            if c.status == "open"
        ]
        if not charges:
            raise ConflictError("the claim's charges are billed elsewhere")
        made, made_lines = await self._build(
            order,
            charges,
            level=level,
            policy=policy,
            status="draft",
            by=by,
            by_module="",
        )
        kept: list[ClaimLine] = []
        for line in made_lines:
            before = next((x for x in lines if x.charge_id == line.charge_id), None)
            again = (
                replace(
                    line,
                    modifiers=before.modifiers,
                    diagnosis_pointers=before.diagnosis_pointers,
                )
                if before is not None
                else line
            )
            await self._store.save_line(again)
            kept.append(again)
        await self._bill_rows(tenant_id, made, charges, kept, by=by)
        return await self.view(tenant_id, made.id)

    async def transfer_balance(
        self,
        tenant_id: UUID,
        by: UUID,
        claim_id: UUID,
        direction: TransferDirection,
        amount_cents: int,
        *,
        reason: str,
    ) -> ClaimView:
        """Move a balance by hand: what the payer owes on the claim to the patient, or what
        the patient owes on the claim's charges back to the claim. The rows of one
        transfer sum to zero."""
        text = clean_note(reason)
        if not text:
            raise ValidationError("say why the balance moves")
        claim = await self._locked(tenant_id, claim_id)
        if not claim.live or claim.status not in SENT:
            raise ConflictError("a balance moves on a claim the payer has had, before it is void")
        if amount_cents <= 0:
            raise ValidationError("move more than nothing")
        lines = await self._store.lines(tenant_id, claim.id)
        charges = {
            c.id: c for c in await self._store.lock_charges(tenant_id, [x.charge_id for x in lines])
        }
        posting = self._new_id()
        moved: list[LedgerRow] = []
        if direction == "to_patient":
            rows = await self._store.rows(tenant_id, claim_id=claim.id)
            owed = [(x.id, balance(r for r in rows if r.claim_line_id == x.id)) for x in lines]
            if amount_cents > sum(max(o, 0) for _k, o in owed):
                raise ValidationError("move no more than the payer owes on the claim")
            for line_id, take in spread(amount_cents, owed):
                line = next(x for x in lines if x.id == line_id)
                charge = charges[line.charge_id]
                moved.append(
                    self._row(
                        posting,
                        "transfer",
                        "insurance",
                        charge,
                        -take,
                        claim_id=claim.id,
                        claim_line_id=line.id,
                        by=by,
                        note=text,
                    )
                )
                moved.append(
                    self._row(posting, "transfer", "patient", charge, take, by=by, note=text)
                )
        else:
            rows = await self._store.rows(tenant_id, charge_ids=list(charges))
            owed = [
                (
                    x.id,
                    balance(r for r in rows if r.party == "patient" and r.charge_id == x.charge_id),
                )
                for x in lines
            ]
            if amount_cents > sum(max(o, 0) for _k, o in owed):
                raise ValidationError("move no more than the patient owes on the claim's charges")
            for line_id, take in spread(amount_cents, owed):
                line = next(x for x in lines if x.id == line_id)
                charge = charges[line.charge_id]
                moved.append(
                    self._row(posting, "transfer", "patient", charge, -take, by=by, note=text)
                )
                moved.append(
                    self._row(
                        posting,
                        "transfer",
                        "insurance",
                        charge,
                        take,
                        claim_id=claim.id,
                        claim_line_id=line.id,
                        by=by,
                        note=text,
                    )
                )
        await self._store.add_rows(moved)
        return await self.view(tenant_id, claim.id)

    async def patient_owed(self, tenant_id: UUID, charge_id: UUID) -> int:
        rows = await self._store.rows(tenant_id, charge_ids=[charge_id])
        return balance(r for r in rows if r.party == "patient")

    async def write_off_patient(
        self, tenant_id: UUID, by: UUID, charge_id: UUID, amount_cents: int, *, reason: str
    ) -> int:
        """What the patient owes on a charge, written off, never more than is owed. Returns
        what is left."""
        text = clean_note(reason)
        if not text:
            raise ValidationError("say why it is written off")
        found = await self._store.lock_charges(tenant_id, [charge_id])
        if not found:
            raise NotFoundError("charge not found")
        charge = found[0]
        owed = await self.patient_owed(tenant_id, charge.id)
        if amount_cents <= 0 or amount_cents > owed:
            raise ValidationError("write off more than nothing and no more than the patient owes")
        await self._store.add_rows(
            [
                self._row(
                    self._new_id(), "write_off", "patient", charge, -amount_cents, by=by, note=text
                )
            ]
        )
        return owed - amount_cents
