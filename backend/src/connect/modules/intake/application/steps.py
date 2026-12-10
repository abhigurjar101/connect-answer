"""The patient's steps on the secure link: paperwork with an e-signature, a photo of the
insurance card, the setup time and the payment. And what staff see of them on the order.

Who the patient is was proven before any of this runs (`PatientDesk`). Each step a
patient finishes writes one activity line, with no values in it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from connect.integrations.ports import OutsideSystemError
from connect.modules.intake.application.engine import Engine, link_kind
from connect.modules.intake.application.ports import CardPayments, IntakeAgent, Outside, Store
from connect.modules.intake.domain.auth_progress import masked_member_id
from connect.modules.intake.domain.card_payments import (
    Accepted,
    AgreementKind,
    AgreementText,
    CardArrangement,
    CardStart,
    PayChoice,
    agreement_text,
    may_stop,
    pay_choice,
    plan_split,
)
from connect.modules.intake.domain.case import Activity, Case
from connect.modules.intake.domain.images import ImageType, card_image, sniff_image
from connect.modules.intake.domain.order_lines import (
    fee_months,
    is_rental,
    rental_months,
    rule_for,
)
from connect.modules.intake.domain.orders import Document, Order, OrderItem
from connect.modules.intake.domain.paperwork import (
    PAPER_TITLE,
    Signature,
    new_signature,
    paper_text,
    version_hash,
)
from connect.modules.intake.domain.ready import minutes_words, step_minutes
from connect.modules.intake.domain.rules import (
    BASIS_LABEL,
    FeeLine,
    allowed_amounts,
    patient_estimate,
)
from connect.modules.intake.domain.setup import (
    PROGRESS_LABEL,
    SLOT_DAYS,
    STEP_LABEL,
    Appointment,
    Payment,
    Progress,
    Slot,
    StepKey,
    day_words,
    live,
    money,
    progress,
    setup_kind,
    slots,
    time_words,
)
from connect.modules.intake.domain.templates import (
    PAPER_KINDS,
    SAMPLE_MARK,
    PaperKind,
    paper_kind,
)
from connect.modules.intake.domain.workflow import Settings, slot_rules
from connect.modules.reference.domain.hcpcs import HcpcsCode, RentalRule
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

StepState = Literal["todo", "done", "info"]
"""`info` is a step with nothing for the patient to do here, such as paying at the setup."""
CardSide = Literal["front", "back"]
CARD_SIDES: tuple[CardSide, ...] = ("front", "back")
CARD_MARK = "card:"


def card_key(tenant_id: UUID, case_id: UUID, side: CardSide) -> str:
    return f"intake/{tenant_id}/cases/{case_id}/insurance-card-{side}"


def card_side(text: str) -> CardSide:
    for side in CARD_SIDES:
        if side == text:
            return side
    raise ValidationError("say which side of the card this is: front or back")


@dataclass(frozen=True, slots=True)
class StepView:
    key: StepKey
    label: str
    state: StepState
    minutes: int = 0
    """About how long the step takes, worked out from the step (`domain/ready.py`)."""


@dataclass(frozen=True, slots=True)
class PaperView:
    kind: PaperKind
    title: str
    text: str
    version: str
    """The hash of the text, which the patient's signature must name."""
    sample: bool
    """True while the client still uses the built-in sample wording."""
    signed_at: datetime | None


@dataclass(frozen=True, slots=True)
class EstimateLine:
    label: str
    cents: int
    rental: bool = False
    """A rental item: `cents` is the first month's price, and the label says "month 1"."""
    patient_cents: int | None = None
    """For a rental: the patient's share of the first month, as a part of the estimate's
    share in proportion to the line's amount. None for a purchase."""


@dataclass(frozen=True, slots=True)
class Estimate:
    lines: tuple[EstimateLine, ...]
    insurance_cents: int
    patient_cents: int
    capped: bool
    """The share was cut to what is left of the out-of-pocket limit."""
    basis: str = "billed"
    """`allowed` when it used the payer's allowed amount, `billed` the billed charge."""
    basis_label: str = ""
    """The basis in words, shown with the estimate."""


@dataclass(frozen=True, slots=True)
class AppointmentView:
    kind: str
    kind_label: str
    day: str
    time: str
    starts_at: datetime
    status: str


@dataclass(frozen=True, slots=True)
class PaymentView:
    available: bool
    """False when the client has no payment provider: the office takes payment at setup."""
    status: str
    """`none` before a payment link is made, then the payment's status."""
    amount_cents: int | None
    url: str
    choices: tuple[PayChoice, ...] = ()
    """The ways to pay on the link with a saved card (decision P22, changed 30 November
    2026). Empty: paying on the provider's page, or at setup, as before."""
    plan_cents: tuple[int, ...] = ()
    """The plan's payments, the first today; they add up to exactly the share."""
    rental_month_cents: int | None = None
    """The patient's estimated share of a rental month, when the order has a rental: the
    card may be kept on file for it."""
    agreements: tuple[AgreementText, ...] = ()
    """The words the patient accepts before a card is saved for later charges."""
    arranged: CardArrangement | None = None
    """What was set up with a saved card."""


@dataclass(frozen=True, slots=True)
class Journey:
    """Everything about the patient's steps on one order. What `public` leaves out is not
    shown before the patient proves who they are."""

    progress: Progress
    progress_label: str
    steps: tuple[StepView, ...]
    papers: tuple[PaperView, ...]
    card: tuple[CardSide, ...]
    """The sides of the insurance card the patient sent."""
    appointment: AppointmentView | None
    payment: PaymentView
    estimate: Estimate | None
    slots: tuple[Slot, ...]
    clinic_address: str
    home_address: str
    first_name: str
    codes: tuple[str, ...]
    doctor: str
    insurance: str
    time_zone: str
    full_name: str = ""
    """The patient's name as on the order, for "Confirm your info"."""
    member_id: str = ""
    """The member ID masked: "ending in 1234"."""
    minutes: int = 0
    """About how long the steps still to do take."""
    minutes_words: str = ""
    reply_by_text: bool = False
    """True when the patient may answer our text: texting is connected and the patient
    agreed to texts. The page then says "or reply to our text"."""
    patient_id: UUID | None = None
    """For staff only (the card on file of this patient); never on the patient's page."""


def _month_one(
    items: Sequence[OrderItem],
    lines: Sequence[tuple[str, int]],
    share: int,
    rules: Mapping[str, RentalRule] | None = None,
    names: Mapping[str, str] | None = None,
    length_of_need: int | None = None,
) -> tuple[EstimateLine, ...]:
    """The estimate's lines, a rental item named "rental, month 1 of 13" with the patient's
    share of that first month. Whether an item is a rental and its months follow its rental
    rule (P30): an item whose category is a purchase gets no rental line. Each item is
    named (the catalogue, the fax's words, else CMS's short description) beside its code:
    the page shows this only after the date of birth; no message carries it (P19). The fee
    schedule's price of a rental is a month's price, so the line's amount is already the
    first month. The share is the estimate's share spread over the lines by their amounts,
    so the rental lines add up to no more than the share."""
    total = sum(cents for _label, cents in lines)
    shown: list[EstimateLine] = []
    for index, (label, cents) in enumerate(lines):
        item = items[index] if index < len(items) else None
        named = (names or {}).get(item.hcpcs, "") if item is not None else ""
        words = f"{named} ({label})" if named else label
        rule = None
        if item is not None:
            rule = (rules or {}).get(item.hcpcs) or rule_for(item.hcpcs)
        if item is None or rule is None or not is_rental(item.price_type, rule):
            shown.append(EstimateLine(words, cents))
            continue
        months = rental_months(item.price_type, length_of_need, rule)
        of = f" of {months}" if months else ""
        part = round(share * cents / total) if total > 0 else 0
        shown.append(EstimateLine(f"{words} rental, month 1{of}", cents, True, min(part, share)))
    return tuple(shown)


def _estimate(
    order: Order | None,
    case: Case,
    fee_lines: Sequence[FeeLine] = (),
    cms: Mapping[str, HcpcsCode] | None = None,
    names: Mapping[str, str] | None = None,
) -> Estimate | None:
    """The patient's share as a short breakdown. Only when it was worked out. The
    breakdown comes from the one estimate (`patient_estimate`), with what it was based on;
    the amount is the share kept on the case, which the payment link uses."""
    share = case.share_cents
    if order is None or share is None:
        return None
    payer_id = case.coverage.payer_id if case.coverage is not None else order.payer_id
    rules = {
        item.hcpcs: rule_for(
            item.hcpcs,
            (cms or {}).get(item.hcpcs),
            fee_months(item.hcpcs, payer_id, order.order_date, fee_lines),
        )
        for item in order.items
    }
    length = order.extras.length_of_need
    if case.coverage is not None:
        allowed = allowed_amounts(order.items, case.coverage.payer_id, order.order_date, fee_lines)
        found = patient_estimate(order.items, case.coverage, allowed)
        if found is not None:
            return Estimate(
                lines=_month_one(order.items, found.lines, share, rules, names, length),
                insurance_cents=max(found.total_cents - share, 0),
                patient_cents=share,
                capped=found.capped,
                basis=found.basis,
                basis_label=found.basis_label,
            )
    priced = tuple(item for item in order.items if item.charge_cents is not None)
    raw = tuple(
        (
            f"{item.hcpcs}{f' x {item.units}' if item.units > 1 else ''}",
            (item.charge_cents or 0) * item.units,
        )
        for item in priced
    )
    lines = _month_one(priced, raw, share, rules, names, length)
    total = sum(line.cents for line in lines)
    left = case.coverage.out_of_pocket_remaining_cents if case.coverage else None
    return Estimate(
        lines=lines,
        insurance_cents=max(total - share, 0),
        patient_cents=share,
        capped=left is not None and share == left and share < total,
        basis="billed",
        basis_label=BASIS_LABEL["billed"],
    )


class PatientSteps:
    def __init__(
        self,
        store: Store,
        engine: Engine,
        outside: Outside,
        *,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._engine = engine
        self._outside = outside
        self._now = now

    # ---- what is shown --------------------------------------------------------------

    async def _estimate_of(self, order: Order | None, case: Case) -> Estimate | None:
        """The estimate with each item's rental rule and name (P30)."""
        if order is None or case.share_cents is None:
            return None
        codes = [item.hcpcs for item in order.items]
        cms = await self._store.hcpcs_codes(case.tenant_id, codes)
        names = await self._engine.item_names(case.tenant_id, [(case, order)])
        return _estimate(
            order,
            case,
            await self._store.fee_lines(case.tenant_id),
            cms,
            names.get(order.id, {}),
        )

    async def journey(
        self, agent: IntakeAgent, case: Case, *, confirm: bool, refresh: bool = True
    ) -> Journey:
        """The steps and their state. `confirm` adds the "confirm your details" step, for a
        registration link. `refresh` asks the payment provider how a pending payment stands
        and keeps the answer; the page shown before the date of birth does not."""
        settings = agent.settings
        off = settings.patient_steps_off
        order = (
            await self._store.get_order(case.tenant_id, case.order_id) if case.order_id else None
        )
        signed: dict[PaperKind, Signature] = {
            s.document: s for s in await self._store.signatures(case.tenant_id, case.id)
        }
        papers = await self._papers(case, settings, signed)
        booked = live(await self._store.appointments(case.tenant_id, case.id))
        estimate = await self._estimate_of(order, case)
        payment = await self._payment_view(agent, case, estimate, refresh=refresh)
        card: tuple[CardSide, ...] = tuple(
            side for side in CARD_SIDES if f"{CARD_MARK}{side}" in case.marks
        )
        steps: list[StepView] = []

        def add(key: StepKey, state: StepState) -> None:
            minutes = step_minutes(key, state, len(PAPER_KINDS))
            steps.append(StepView(key, STEP_LABEL[key], state, minutes))

        if confirm:
            add("confirm", "done" if "registered" in case.marks else "todo")
        if "paperwork" not in off:
            done = all(kind in signed for kind in PAPER_KINDS)
            add("paperwork", "done" if done else "todo")
        if "card" not in off:
            add("card", "done" if len(card) == 2 else "todo")
        if "setup" not in off:
            add("setup", "done" if booked is not None else "todo")
        if "payment" not in off:
            set_up = payment.arranged is not None and payment.arranged.status in (
                "active",
                "completed",
            )
            state: StepState = (
                "done"
                if payment.status == "paid" or set_up
                else "todo"
                if payment.available
                else "info"
            )
            add("payment", state)
        left = sum(step.minutes for step in steps if step.state == "todo")
        where = progress(
            case.stage, case.state, booked=booked is not None and booked.status == "confirmed"
        )
        taken = await self._store.taken_slots(
            case.tenant_id, self._now(), self._now() + timedelta(days=SLOT_DAYS + 31)
        )
        return Journey(
            progress=where,
            progress_label=PROGRESS_LABEL[where],
            steps=tuple(steps),
            papers=papers,
            card=card,
            appointment=self._appointment_view(booked, settings) if booked else None,
            payment=payment,
            estimate=estimate,
            slots=tuple(slots(self._now(), slot_rules(settings), taken)),
            clinic_address=settings.clinic_address,
            home_address=", ".join(
                part
                for part in (
                    case.written("patient_address"),
                    case.written("patient_city"),
                    " ".join(
                        p for p in (case.value("patient_state"), case.value("patient_zip")) if p
                    ),
                )
                if part
            ),
            first_name=case.written("patient_first_name"),
            codes=tuple(item.hcpcs for item in order.items) if order else case.all("hcpcs_codes"),
            doctor=order.physician_name if order else case.written("physician_name"),
            insurance=case.written("payer_name")
            or (case.coverage.plan_name if case.coverage else ""),
            time_zone=settings.time_zone,
            full_name=" ".join(
                part
                for part in (
                    case.written("patient_first_name"),
                    case.written("patient_last_name"),
                )
                if part
            ),
            member_id=masked_member_id(case.value("member_id")),
            minutes=left,
            minutes_words=minutes_words(left),
            reply_by_text=await self._reply_by_text(case),
            patient_id=case.patient_id,
        )

    async def _reply_by_text(self, case: Case) -> bool:
        """Whether the patient may answer our text: texting connected and consent on file."""
        if case.patient_id is None or not self._engine.texting_ready():
            return False
        consent = await self._engine.patients.consent(case.tenant_id, case.patient_id)
        return consent.allows("text")

    async def _papers(
        self, case: Case, settings: Settings, signed: dict[PaperKind, Signature]
    ) -> tuple[PaperView, ...]:
        views: list[PaperView] = []
        for kind in PAPER_KINDS:
            done = signed.get(kind)
            if done is not None:
                # A signed document keeps the words that were signed.
                text = done.text
            else:
                text, _version = await self._paper(case.tenant_id, kind, settings)
            views.append(
                PaperView(
                    kind=kind,
                    title=PAPER_TITLE[kind],
                    text=text,
                    version=version_hash(text),
                    sample=text.startswith(SAMPLE_MARK),
                    signed_at=done.signed_at if done else None,
                )
            )
        return tuple(views)

    async def _paper(self, tenant_id: UUID, kind: PaperKind, settings: Settings) -> tuple[str, int]:
        template = await self._store.template(tenant_id, kind, "document")
        text = paper_text(
            kind,
            template.body if template else "",
            practice=settings.practice_name,
            callback_phone=settings.callback_phone,
        )
        return text, template.version if template else 0

    @staticmethod
    def _appointment_view(booked: Appointment, settings: Settings) -> AppointmentView:
        return AppointmentView(
            kind=booked.kind,
            kind_label="Home visit" if booked.kind == "home" else "In clinic",
            day=day_words(booked.starts_at, settings.time_zone),
            time=time_words(booked.starts_at, booked.ends_at, settings.time_zone),
            starts_at=booked.starts_at,
            status=booked.status,
        )

    async def _payment_view(
        self, agent: IntakeAgent, case: Case, estimate: Estimate | None, *, refresh: bool
    ) -> PaymentView:
        payment = await self._store.payment(case.tenant_id, case.id)
        if refresh and payment is not None and payment.status == "pending":
            payment = await self._refresh(case, payment)
        available = (
            self._outside.payments is not None
            and case.share_cents is not None
            and case.share_cents > 0
        )
        arranged = await self._arranged(case, refresh=refresh)
        view = PaymentView(
            available=available or (payment is not None and payment.status == "paid"),
            status=payment.status if payment else "none",
            amount_cents=payment.amount_cents if payment else case.share_cents,
            url=payment.url if payment and payment.status == "pending" else "",
            arranged=arranged,
        )
        if (
            not available
            or self._cards() is None
            or not self._may_save_card(agent)
            or (payment is not None and payment.status == "paid")
            or (arranged is not None and arranged.status != "waiting_card")
        ):
            return view
        share = case.share_cents or 0
        rental = _rental_month(estimate)
        practice, phone = agent.settings.practice_name, agent.settings.callback_phone
        plan = plan_split(share)
        kinds: list[AgreementKind] = ["after_setup"]
        if plan:
            kinds.insert(0, "plan")
        if rental:
            kinds.append("rental")
        return replace(
            view,
            choices=("full", "plan", "after_setup") if plan else ("full", "after_setup"),
            plan_cents=plan,
            rental_month_cents=rental or None,
            agreements=tuple(
                agreement_text(
                    kind,
                    practice=practice,
                    phone=phone,
                    total_cents=share,
                    rental_month_cents=rental,
                )
                for kind in kinds
            ),
        )

    def _cards(self) -> CardPayments | None:
        found = self._store.card_payments()
        return found if found is not None and found.ready() else None

    @staticmethod
    def _may_save_card(agent: IntakeAgent) -> bool:
        """Nothing is charged in Shadow, so a card is not saved for later charges there."""
        return agent.settings.level("scheduling_assistant") != "shadow"

    async def _arranged(self, case: Case, *, refresh: bool) -> CardArrangement | None:
        cards = self._store.card_payments()
        if cards is None:
            return None
        found = await cards.arrangement(case.tenant_id, case.id)
        if refresh and found is not None and found.status == "waiting_card" and cards.ready():
            try:
                settled = await cards.settle(case.tenant_id, case.id)
            except OutsideSystemError:
                return found
            if settled is not None and settled.status != found.status:
                await self._say(case, "done", "The patient saved a card for the payment.")
            return settled or found
        return found

    async def _refresh(self, case: Case, payment: Payment) -> Payment:
        """Ask the provider how a payment stands, and keep the answer."""
        port = self._outside.payments
        if port is None or not payment.session_id:
            return payment
        try:
            state = await asyncio.to_thread(port.status, payment.session_id)
        except OutsideSystemError:
            return payment
        if state == payment.status:
            return payment
        payment = replace(payment, status=state, updated_at=self._now())
        await self._store.save_payment(payment)
        if state == "paid":
            await self._say(case, "done", "The patient paid on the payment page.")
        return payment

    # ---- what the patient does ------------------------------------------------------

    async def sign(
        self,
        agent: IntakeAgent,
        case: Case,
        *,
        document: str,
        name: str,
        drawing: bytes,
        version: str,
        ip: str,
        user_agent: str,
    ) -> None:
        """Record a signature. Once only: a signed document is never changed."""
        self._step_on(agent, "paperwork")
        kind = paper_kind(document)
        if any(s.document == kind for s in await self._store.signatures(case.tenant_id, case.id)):
            raise ConflictError("this document is already signed")
        text, template_version = await self._paper(case.tenant_id, kind, agent.settings)
        signature = new_signature(
            id=new_id(),
            tenant_id=case.tenant_id,
            case_id=case.id,
            document=kind,
            text=text,
            template_version=template_version,
            shown_version=version,
            name=name,
            drawing=drawing,
            ip=ip,
            user_agent=user_agent,
            at=self._now(),
        )
        await self._store.add_signature(signature)
        await self._say(case, "done", f"The patient signed the {PAPER_TITLE[kind].lower()}.")

    async def card(self, agent: IntakeAgent, case: Case, *, side: str, data: bytes) -> None:
        """A photo of one side of the insurance card. It is kept with the order as an
        insurance card document, and the order checks its documents again."""
        self._step_on(agent, "card")
        which = card_side(side)
        kind = card_image(data)
        await self._outside.files.put(
            key=card_key(case.tenant_id, case.id, which), data=data, content_type=kind
        )
        documents = case.documents
        if not any(doc.kind == "insurance" and not doc.pages for doc in documents):
            # Not a fax page: a document with no pages, of the insurance card type.
            documents = (*documents, Document("insurance", ()))
        case = replace(
            case,
            documents=documents,
            marks=case.marks | {f"{CARD_MARK}{which}"},
            updated_at=self._now(),
        )
        await self._say(
            case, "done", f"The patient sent a photo of the {which} of the insurance card."
        )
        await self._engine.documents_changed(case)

    async def request_setup(
        self,
        agent: IntakeAgent,
        case: Case,
        *,
        kind: str,
        starts_at: datetime,
        address: str,
        reminder: bool,
    ) -> None:
        """The patient asks for a setup time. It is a request until a person confirms it."""
        self._step_on(agent, "setup")
        how = setup_kind(kind)
        settings = agent.settings
        booked = live(await self._store.appointments(case.tenant_id, case.id))
        if booked is not None and booked.status == "confirmed":
            raise ConflictError("your setup time is already booked; call us to change it")
        now = self._now()
        # Two patients asking for the same time at once: the second waits here until the
        # first is saved, then counts it.
        await self._store.lock_slot(case.tenant_id, starts_at)
        taken = await self._store.taken_slots(
            case.tenant_id, now, now + timedelta(days=SLOT_DAYS + 31)
        )
        if booked is not None and booked.starts_at in taken:
            # The patient's own earlier request does not block the new one.
            taken.remove(booked.starts_at)
        free = {slot.starts_at: slot for slot in slots(now, slot_rules(settings), taken)}
        slot = free.get(starts_at)
        if slot is None:
            raise ValidationError("that time is no longer free; please choose another")
        where = " ".join(address.split())[:300]
        if how == "home" and not where:
            raise ValidationError("give the address for the home visit")
        if booked is not None:
            await self._store.save_appointment(replace(booked, status="cancelled"))
        await self._store.add_appointment(
            Appointment(
                id=new_id(),
                tenant_id=case.tenant_id,
                case_id=case.id,
                kind=how,
                starts_at=slot.starts_at,
                ends_at=slot.ends_at,
                status="requested",
                requested_at=now,
                reminder=reminder,
                address=where if how == "home" else "",
                contact_id=case.patient_id,
                order_id=case.order_id,
            )
        )
        await self._say(case, "flag", "The patient asked for a setup time. Confirm it.")
        await self._engine.event(case.tenant_id, case.id, "appointment_requested")

    async def pay(
        self,
        agent: IntakeAgent,
        case: Case,
        *,
        purpose: str,
        choice: str = "full",
        keep_card: bool = False,
        accepted: Sequence[Accepted] = (),
    ) -> None:
        """Make the payment link at the provider. The patient pays on the provider's page;
        no card number is taken here. A plan, a charge after setup or keeping the card for
        the monthly rental saves the card on the provider's page instead, once the patient
        accepted the agreement it needs."""
        self._step_on(agent, "payment")
        how = pay_choice(choice)
        if how != "full" or keep_card:
            await self._save_card(agent, case, purpose, how, keep_card, tuple(accepted))
            return
        port = self._outside.payments
        if port is None:
            raise ValidationError(
                "Paying online is not set up. The office will take payment at setup."
            )
        amount = case.share_cents
        if amount is None or amount <= 0:
            raise ValidationError(
                "There is nothing to pay online. The office will tell you the cost."
            )
        payment = await self._store.payment(case.tenant_id, case.id)
        if payment is not None and payment.status == "paid":
            return
        order = (
            await self._store.get_order(case.tenant_id, case.order_id) if case.order_id else None
        )
        practice = agent.settings.practice_name or "Your medical equipment provider"
        # The provider sends the patient back to the same secure link.
        return_url = self._engine.patient_link(case, agent, purpose)
        try:
            session = await asyncio.to_thread(
                lambda: port.create_session(
                    amount_cents=amount,
                    description=f"{practice}, order {order.number if order else case.number}",
                    return_url=return_url,
                    idempotency_key=f"payment:{case.id}:{amount}",
                )
            )
        except OutsideSystemError as error:
            raise ValidationError(
                "Paying online is not working now. Please try again later."
            ) from error
        now = self._now()
        payment = Payment(
            id=payment.id if payment else new_id(),
            tenant_id=case.tenant_id,
            case_id=case.id,
            amount_cents=amount,
            status="pending",
            created_at=payment.created_at if payment else now,
            updated_at=now,
            session_id=session.id,
            url=session.url,
            contact_id=case.patient_id,
        )
        await self._store.save_payment(payment)
        await self._say(case, "info", "The patient opened the payment page.")
        await self._refresh(case, payment)

    async def stop_card_charges(self, case: Case) -> CardArrangement:
        """The patient stops every future charge of a plan or the monthly rental (decision
        P31). Who the patient is was proven before this runs. Billing stops the charges,
        revokes the agreement, removes the card when nothing else uses it, raises "Patient
        stopped card charges" for a person, and sends the patient a confirmation."""
        cards = self._store.card_payments()
        found = await cards.arrangement(case.tenant_id, case.id) if cards is not None else None
        if cards is None or found is None or not may_stop(found):
            raise ValidationError("There are no future card charges to stop.")
        stopped = await cards.stop(case.tenant_id, case.id)
        await self._say(
            case, "flag", "The patient stopped future card charges on the link. Follow up."
        )
        return stopped

    async def _save_card(
        self,
        agent: IntakeAgent,
        case: Case,
        purpose: str,
        choice: PayChoice,
        keep_card: bool,
        accepted: tuple[Accepted, ...],
    ) -> None:
        """Keep the agreements and make the provider's page where the card is saved. The
        choices and the amounts are worked out here again, never taken from the page."""
        cards = self._cards()
        if cards is None or self._outside.payments is None or not self._may_save_card(agent):
            raise ValidationError(
                "Saving a card is not set up. The office will take payment at setup."
            )
        if case.patient_id is None:
            raise ValidationError("Please call the office to set up your payment.")
        order = (
            await self._store.get_order(case.tenant_id, case.order_id) if case.order_id else None
        )
        estimate = await self._estimate_of(order, case)
        view = await self._payment_view(agent, case, estimate, refresh=False)
        if choice not in view.choices:
            raise ValidationError("This way to pay is not offered for this order.")
        if keep_card and not view.rental_month_cents:
            raise ValidationError("There is no monthly rental to keep the card for.")
        shown = {a.kind: a for a in view.agreements}
        for one in accepted:
            current = shown.get(one.kind)
            if current is None or current.version != one.version:
                raise ValidationError("The agreement changed. Please read it again.")
        practice = agent.settings.practice_name or "Your medical equipment provider"
        await cards.start(
            CardStart(
                tenant_id=case.tenant_id,
                case_id=case.id,
                contact_id=case.patient_id,
                order_id=case.order_id,
                choice=choice,
                keep_card=keep_card,
                total_cents=case.share_cents or 0,
                count=len(view.plan_cents) if choice == "plan" else 1,
                rental_month_cents=view.rental_month_cents or 0,
                accepted=tuple(replace(one, text=shown[one.kind].text) for one in accepted),
                description=f"{practice}, order {order.number if order else case.number}",
                return_url=self._engine.patient_link(case, agent, purpose),
            )
        )
        await self._say(case, "info", "The patient chose how to pay and opened the card page.")

    # ---- staff ----------------------------------------------------------------------

    async def _staff_case(self, tenant_id: UUID, case_id: UUID) -> tuple[IntakeAgent, Case]:
        agent = await self._store.agent(tenant_id)
        case = await self._store.get_case(tenant_id, case_id) if agent else None
        if agent is None or case is None:
            raise NotFoundError("case not found")
        return agent, case

    async def for_staff(self, tenant_id: UUID, case_id: UUID) -> Journey:
        """The patient's steps on an order, as staff see them."""
        agent, case = await self._staff_case(tenant_id, case_id)
        return await self.journey(agent, case, confirm=True)

    async def remind_now(self, tenant_id: UUID, case_id: UUID, *, by: UUID) -> None:
        """Send reminder now: the next reminder for the patient's steps still to do goes
        at once, as any patient message a person sends. Consent, the team member's level
        and the contact hours apply (outside them it waits for the next start). It is
        refused when the patient was sent this link, or has one waiting to go, within the
        client's `reminder_gap_hours`, so a patient is never reminded twice in a short time.
        """
        agent, case = await self._staff_case(tenant_id, case_id)
        if case.state in ("closed", "done"):
            raise ConflictError("this order is finished, so there is nothing to remind")
        journey = await self.journey(agent, case, confirm=True, refresh=False)
        if not any(step.state == "todo" for step in journey.steps):
            raise ValidationError("The patient has no step left to do.")
        if case.patient_id is None:
            raise ValidationError("The patient is not known yet.")
        kind = link_kind(case)
        now = self._now()
        gap = timedelta(hours=agent.settings.reminder_gap_hours)
        known = await self._store.messages(tenant_id, case_id)
        same = [m for m in known if m.audience == "patient" and m.kind == kind]
        recent = [
            m
            for m in same
            if m.status == "scheduled"
            or (
                m.status in ("queued", "sent", "delivered")
                and (m.sent_at or m.created_at) > now - gap
            )
        ]
        if recent:
            hours = agent.settings.reminder_gap_hours
            raise ConflictError(
                "The patient was sent this link less than "
                f"{hours} hour{'s' if hours != 1 else ''} ago, or it is waiting to go. "
                "Try again later."
            )
        consent = await self._engine.patients.consent(tenant_id, case.patient_id)
        channels = consent.channels()
        if not channels:
            raise ValidationError("There is no recorded consent to message this patient.")
        attempt = 1 + max((m.attempt for m in same), default=0)
        for channel in channels:
            await self._engine.send_later(
                tenant_id, case_id, kind, channel, None, by=by, attempt=attempt
            )
        await self._say(case, "info", "A person sent the patient a reminder of the steps now.")

    async def signed_record(
        self, tenant_id: UUID, case_id: UUID, document: str
    ) -> tuple[str, bytes]:
        agent, case = await self._staff_case(tenant_id, case_id)
        return await self.signed_pdf(agent, case, document)

    async def card_for(self, tenant_id: UUID, case_id: UUID, side: str) -> tuple[ImageType, bytes]:
        _agent, case = await self._staff_case(tenant_id, case_id)
        return await self.card_photo(case, side)

    async def signed_pdf(self, agent: IntakeAgent, case: Case, document: str) -> tuple[str, bytes]:
        kind = paper_kind(document)
        found = next(
            (
                s
                for s in await self._store.signatures(case.tenant_id, case.id)
                if s.document == kind
            ),
            None,
        )
        if found is None:
            raise NotFoundError("this document is not signed yet")
        printer = self._outside.forms
        if printer is None:
            raise ValidationError("Printing is not set up.")
        data = await asyncio.to_thread(
            lambda: printer.signed(
                found,
                client_name=agent.settings.practice_name,
                time_zone=agent.settings.time_zone,
            )
        )
        return f"{case.number}-{kind.replace('_', '-')}-signed.pdf", data

    async def card_photo(self, case: Case, side: str) -> tuple[ImageType, bytes]:
        which = card_side(side)
        if f"{CARD_MARK}{which}" not in case.marks:
            raise NotFoundError("the patient has not sent this side of the card")
        data = await self._outside.files.get(key=card_key(case.tenant_id, case.id, which))
        kind = sniff_image(data)
        if kind is None:
            raise NotFoundError("the photo could not be read")
        return kind, data

    # ---- helpers --------------------------------------------------------------------

    @staticmethod
    def _step_on(agent: IntakeAgent, step: str) -> None:
        if step in agent.settings.patient_steps_off:
            raise NotFoundError("this step is not used")

    async def _say(self, case: Case, kind: Literal["done", "flag", "info"], text: str) -> None:
        await self._store.add_activity(
            Activity(
                id=new_id(),
                tenant_id=case.tenant_id,
                case_id=case.id,
                at=self._now(),
                sub="scheduling_assistant",
                kind=kind,
                text=text,
            )
        )


def _rental_month(estimate: Estimate | None) -> int:
    """The patient's estimated share of a rental month: of month 1, which the estimate
    shows. 0 when the order has no rental."""
    if estimate is None:
        return 0
    return sum(line.patient_cents or 0 for line in estimate.lines if line.rental)


def estimate_words(estimate: Estimate) -> tuple[tuple[str, str], ...]:
    """The breakdown as label and amount, for a page or a test."""
    return (
        *((line.label, money(line.cents)) for line in estimate.lines),
        ("Insurance pays (estimate)", f"-{money(estimate.insurance_cents)}"),
        ("You pay (estimate)", money(estimate.patient_cents)),
    )
