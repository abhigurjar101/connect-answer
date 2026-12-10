"""What a patient does from a link in a text or email: register, sign the paperwork, send
a photo of the insurance card, pick a setup time, pay, and say how it went. There is no
sign-in. The link is signed, and the patient proves who they are with their date of birth
before anything is saved or any detail of the order is shown. The link carries the time it
stops working, covered by its signature. It also stops when the order is closed or
cancelled, except the feedback link. Five wrong dates of birth in a row lock it for 30
minutes; fifteen in a day lock it until staff send a new link."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Literal, cast, get_args
from uuid import UUID

from connect.modules.intake.application.engine import Engine
from connect.modules.intake.application.ports import IntakeAgent, LinkGuard, Outside, Store
from connect.modules.intake.application.steps import Journey, PatientSteps, StepView
from connect.modules.intake.domain.card_payments import Accepted
from connect.modules.intake.domain.case import Activity, Case, Note
from connect.modules.intake.domain.fields import normalise
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.domain.ready import OPENED
from connect.modules.intake.domain.templates import LINK_PURPOSE, PatientKind
from connect.platform.common.errors import NotFoundError, PermissionDeniedError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

Purpose = Literal["register", "schedule", "feedback"]
PURPOSES: tuple[Purpose, ...] = get_args(Purpose)
MAX_WRONG_BIRTH_DATES = 5
"""Wrong tries in a row that lock the links for `LOCK_TIME`."""
LOCK_TIME = timedelta(minutes=30)
MAX_WRONG_IN_A_DAY = 15
"""Wrong tries in a day that lock the links until staff send a new link."""
LOCKED = "Too many tries. Please wait 30 minutes and try again, or call the office."
BLOCKED = "This link no longer works. Please call the office for a new one."
PATIENT = UUID(int=0)
"""Who wrote a note the patient sent from a link: nobody signed in."""
OLD_LINK_DAYS = 30
"""A link made before links carried an expiry works until this many days after its order
was made."""
EXPIRED = "This link has expired. Please call the office for a new one."
STOPPED = "This link no longer works because the order is closed. Please call the office."
LinkState = Literal["", "expired", "stopped"]


def link_message(tenant_id: UUID, case_id: UUID, purpose: str, expires: int | None = None) -> str:
    """What is signed to make a patient link. `expires` is the time it stops working, in
    seconds since 1970. A link made before links carried it has none."""
    signed = f"{tenant_id}:{case_id}:{purpose}"
    return signed if expires is None else f"{signed}:{expires}"


@dataclass(frozen=True, slots=True)
class LinkTerms:
    """What a verified link says about itself."""

    expires: datetime | None
    """When it stops working. None for a link in the old format, which works until
    `OLD_LINK_DAYS` after its order was made."""


def expiry_of(expires: int | None) -> LinkTerms | None:
    """The terms of a link from its `e` value, or None when the value is not a time."""
    if expires is None:
        return LinkTerms(None)
    try:
        return LinkTerms(datetime.fromtimestamp(expires, UTC))
    except OverflowError, OSError, ValueError:
        return None


@dataclass(frozen=True, slots=True)
class PatientPage:
    purpose: Purpose
    practice: str
    open: bool
    """False when there is nothing left for the patient to do here."""
    phone: str = ""
    """The client's phone, for "Questions? Call us"."""
    progress: str = ""
    progress_label: str = ""
    """Where the order stands, in plain words. Nothing clinical."""
    steps: tuple[StepView, ...] = ()
    """The patient's steps and whether each is done. Nothing clinical."""
    link_state: LinkState = ""
    """`expired` or `stopped` when the link no longer works. The page then shows nothing
    of the order."""


STEP_PURPOSES: frozenset[str] = frozenset({"register", "schedule"})
"""The links that carry the patient's steps. The feedback link does not."""


class PatientDesk:
    def __init__(
        self,
        store: Store,
        engine: Engine,
        *,
        commit: Callable[[], Awaitable[None]] | None = None,
        now: Callable[[], datetime] = utcnow,
        outside: Outside | None = None,
        link: LinkTerms | None = None,
    ) -> None:
        self._store = store
        # What the verified link says. None only where no link was verified, in tests.
        self._link = link
        self._engine = engine
        self._now = now
        # Saves a wrong try at once, so refusing the request does not undo the count.
        self._commit = commit
        self._steps = PatientSteps(store, engine, outside, now=now) if outside else None

    async def page(self, tenant_id: UUID, case_id: UUID, purpose: str) -> PatientPage:
        """What anyone holding the link sees: where the order stands and the steps, with no
        clinical detail."""
        which = _purpose(purpose)
        case, practice = await self._case(tenant_id, case_id)
        agent = await self._store.agent(tenant_id)
        state = await self._link_state(case, which)
        if state:
            phone = agent.settings.callback_phone if agent else ""
            return PatientPage(which, practice, False, phone=phone, link_state=state)
        if agent is None or which not in STEP_PURPOSES or self._steps is None:
            return PatientPage(which, practice, self._open(case, which))
        # Before the date of birth nothing is written and the payment provider is not asked.
        journey = await self._steps.journey(agent, case, confirm=which == "register", refresh=False)
        return self._page(which, practice, agent, case, journey)

    def _page(
        self, which: Purpose, practice: str, agent: IntakeAgent, case: Case, journey: Journey
    ) -> PatientPage:
        left = any(step.state == "todo" for step in journey.steps)
        return PatientPage(
            which,
            practice,
            case.state != "closed" and (left or self._open(case, which)),
            phone=agent.settings.callback_phone,
            progress=journey.progress,
            progress_label=journey.progress_label,
            steps=journey.steps,
        )

    async def verify(
        self, tenant_id: UUID, case_id: UUID, purpose: str, *, birth_date: str
    ) -> tuple[PatientPage, Journey]:
        """The patient proves who they are with the date of birth. Only then are the order's
        details shown: the equipment, the doctor, the insurance and the cost."""
        case, agent, which, steps = await self._proven(tenant_id, case_id, purpose, birth_date)
        await self._opened(case, which)
        journey = await steps.journey(agent, case, confirm=which == "register")
        return self._page(which, agent.settings.practice_name, agent, case, journey), journey

    async def _opened(self, case: Case, purpose: Purpose) -> None:
        """Keep that the patient opened the link of the newest message that carried this
        link, the first time only: its status then says "Opened". Counted once the date of
        birth matched, so a link preview made by a phone or a mail scanner does not count.
        Nothing is added to the message itself, and no tracking pixel is used."""
        carried = [
            m
            for m in await self._store.messages(case.tenant_id, case.id)
            if m.audience == "patient"
            and m.status in ("queued", "sent", "delivered")
            and LINK_PURPOSE.get(cast(PatientKind, m.kind)) == purpose
        ]
        if not carried:
            return
        newest = max(carried, key=lambda m: m.sent_at or m.created_at)
        mark = f"{OPENED}{newest.id}"
        if mark in case.marks:
            return
        fresh = await self._store.lock_case(case.tenant_id, case.id)
        if fresh is None or mark in fresh.marks:
            return
        await self._store.save_case(replace(fresh, marks=fresh.marks | {mark}))
        await self._say(case, "info", "The patient opened the link from our message.")

    async def sign(
        self,
        tenant_id: UUID,
        case_id: UUID,
        purpose: str,
        *,
        birth_date: str,
        document: str,
        name: str,
        drawing: bytes,
        version: str,
        ip: str,
        user_agent: str,
    ) -> tuple[PatientPage, Journey]:
        case, agent, _which, steps = await self._proven(tenant_id, case_id, purpose, birth_date)
        await steps.sign(
            agent,
            case,
            document=document,
            name=name,
            drawing=drawing,
            version=version,
            ip=ip,
            user_agent=user_agent,
        )
        return await self.verify(tenant_id, case_id, purpose, birth_date=birth_date)

    async def card(
        self,
        tenant_id: UUID,
        case_id: UUID,
        purpose: str,
        *,
        birth_date: str,
        side: str,
        data: bytes,
    ) -> tuple[PatientPage, Journey]:
        case, agent, _which, steps = await self._proven(tenant_id, case_id, purpose, birth_date)
        await steps.card(agent, case, side=side, data=data)
        return await self.verify(tenant_id, case_id, purpose, birth_date=birth_date)

    async def setup(
        self,
        tenant_id: UUID,
        case_id: UUID,
        purpose: str,
        *,
        birth_date: str,
        kind: str,
        starts_at: datetime,
        address: str,
        reminder: bool,
    ) -> tuple[PatientPage, Journey]:
        case, agent, _which, steps = await self._proven(tenant_id, case_id, purpose, birth_date)
        await steps.request_setup(
            agent, case, kind=kind, starts_at=starts_at, address=address, reminder=reminder
        )
        return await self.verify(tenant_id, case_id, purpose, birth_date=birth_date)

    async def pay(
        self,
        tenant_id: UUID,
        case_id: UUID,
        purpose: str,
        *,
        birth_date: str,
        choice: str = "full",
        keep_card: bool = False,
        accepted: Sequence[Accepted] = (),
    ) -> tuple[PatientPage, Journey]:
        case, agent, _which, steps = await self._proven(tenant_id, case_id, purpose, birth_date)
        await steps.pay(
            agent, case, purpose=purpose, choice=choice, keep_card=keep_card, accepted=accepted
        )
        return await self.verify(tenant_id, case_id, purpose, birth_date=birth_date)

    async def stop_charges(
        self, tenant_id: UUID, case_id: UUID, purpose: str, *, birth_date: str
    ) -> tuple[PatientPage, Journey]:
        """The patient stops future card charges (decision P31), once the date of birth
        matched, as for every other step on the link."""
        case, _agent, _which, steps = await self._proven(tenant_id, case_id, purpose, birth_date)
        await steps.stop_card_charges(case)
        return await self.verify(tenant_id, case_id, purpose, birth_date=birth_date)

    async def _proven(
        self, tenant_id: UUID, case_id: UUID, purpose: str, birth_date: str
    ) -> tuple[Case, IntakeAgent, Purpose, PatientSteps]:
        """The case, once the date of birth matched. Wrong tries count as they always did."""
        which = _purpose(purpose)
        case, _practice = await self._find(tenant_id, case_id, which)
        if which not in STEP_PURPOSES or self._steps is None:
            raise NotFoundError("this link is not valid")
        await self._prove(case, birth_date)
        if case.state == "closed":
            raise ValidationError("this order is closed; please call us")
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("this link is not valid")
        return case, agent, which, self._steps

    async def register(
        self,
        tenant_id: UUID,
        case_id: UUID,
        *,
        birth_date: str,
        phone: str,
        email: str,
        consent_text: bool,
        consent_email: bool,
        corrections: Mapping[str, str] | None = None,
    ) -> None:
        """The patient confirms their details: phone, email and consent are kept; a name,
        address or insurance the patient says is wrong goes to a person as a note, and the
        record is not changed by itself. A signed document is never changed (decision
        P20): a correction after signing is for the person to handle."""
        case, _practice = await self._find(tenant_id, case_id, "register")
        patient_id = await self._prove(case, birth_date)
        if not self._open(case, "register"):
            return
        fixes = clean_corrections(corrections or {})
        number = normalise("phone", phone) if phone.strip() else ""
        address = email.strip()
        if phone.strip() and not number:
            raise ValidationError("enter a 10-digit phone number")
        if address and ("@" not in address or len(address) > 320):
            raise ValidationError("enter a valid email address")
        if consent_text and not number:
            raise ValidationError("give a phone number to get text messages")
        if consent_email and not address:
            raise ValidationError("give an email address to get emails")
        await self._engine.patients.save_consent(
            tenant_id,
            patient_id,
            Consent(text=consent_text, email=consent_email, phone=number, email_address=address),
        )
        if fixes:
            await self._corrections(case, fixes)
        await self._engine.event(tenant_id, case_id, "registered")

    async def _corrections(self, case: Case, fixes: tuple[tuple[str, str], ...]) -> None:
        """The patient's corrections go in an open note, which is sealed and is a task for
        a person. The activity line, which is not sealed, names only what to check."""
        signed = bool(await self._store.signatures(case.tenant_id, case.id))
        lines = "\n".join(f"{CORRECTION_LABEL[key]}: {text}" for key, text in fixes)
        after = "\nSome documents are already signed. They stay as signed." if signed else ""
        await self._store.add_note(
            Note(
                id=new_id(),
                tenant_id=case.tenant_id,
                case_id=case.id,
                kind="",
                reason="",
                severity="",
                text=(
                    "The patient says these details are wrong. Check them and correct the "
                    f"record if they are right:\n{lines}{after}"
                ),
                created_by=PATIENT,
                created_at=self._now(),
            )
        )
        what = ", ".join(CORRECTION_LABEL[key].lower() for key, _text in fixes)
        await self._say(
            case, "flag", f"The patient asked to correct their {what}. Review the note."
        )

    async def schedule(
        self, tenant_id: UUID, case_id: UUID, *, birth_date: str, preferred: str
    ) -> None:
        case, _practice = await self._find(tenant_id, case_id, "schedule")
        await self._prove(case, birth_date)
        wanted = " ".join(preferred.split())[:120]
        if not wanted:
            raise ValidationError("say when you would like the setup")
        if not self._open(case, "schedule"):
            return
        # The patient's own words go in a note, which is sealed. The activity list is not,
        # so its line says only that there is something to see.
        await self._store.add_note(
            Note(
                id=new_id(),
                tenant_id=tenant_id,
                case_id=case_id,
                kind="",
                reason="",
                severity="",
                text=f"The patient asked for this setup time: {wanted}.",
                created_by=PATIENT,
                created_at=self._now(),
            )
        )
        await self._say(case, "flag", "The patient asked for a setup time. See the notes.")

    async def feedback(self, tenant_id: UUID, case_id: UUID, *, rating: int) -> None:
        """A rating is taken once. Sending it again changes nothing."""
        case, _practice = await self._find(tenant_id, case_id, "feedback")
        if not 1 <= rating <= 5:
            raise ValidationError("choose a rating from 1 to 5")
        guard = await self._store.link_guard(tenant_id, case_id)
        if guard.feedback_at is not None:
            return
        await self._store.save_link_guard(replace(guard, feedback_at=self._now()))
        await self._say(case, "info", f"The patient rated the setup {rating} out of 5.")

    async def _find(self, tenant_id: UUID, case_id: UUID, purpose: Purpose) -> tuple[Case, str]:
        """The case, once the link still works for it."""
        case, practice = await self._case(tenant_id, case_id)
        state = await self._link_state(case, purpose)
        if state:
            raise PermissionDeniedError(EXPIRED if state == "expired" else STOPPED)
        return case, practice

    async def _case(self, tenant_id: UUID, case_id: UUID) -> tuple[Case, str]:
        agent = await self._store.agent(tenant_id)
        case = await self._store.get_case(tenant_id, case_id) if agent else None
        if agent is None or case is None:
            raise NotFoundError("this link is not valid")
        return case, agent.settings.practice_name

    async def _link_state(self, case: Case, purpose: Purpose) -> LinkState:
        """Whether the link still works: not past its time, and, except for the feedback
        link, its order not closed or cancelled."""
        order = (
            await self._store.get_order(case.tenant_id, case.order_id) if case.order_id else None
        )
        if self._link is not None:
            made = order.created_at if order is not None else case.created_at
            ends = self._link.expires or made + timedelta(days=OLD_LINK_DAYS)
            if self._now() >= ends:
                return "expired"
        if purpose != "feedback" and (
            case.state == "closed" or (order is not None and order.state == "cancelled")
        ):
            return "stopped"
        return ""

    @staticmethod
    def _open(case: Case, purpose: Purpose) -> bool:
        if case.state == "closed":
            return False
        if purpose == "register":
            return "registered" not in case.marks and case.state != "done"
        if purpose == "schedule":
            return "setup_done" not in case.marks and case.state != "done"
        return True

    async def _prove(self, case: Case, birth_date: str) -> UUID:
        """The date of birth must match. A few wrong tries in a row lock the links for a
        while; too many in a day lock them until staff send a new link. The count is held
        for this request, so parallel requests are counted one after the other, and only
        the count is written, never the case."""
        if case.patient_id is None:
            raise PermissionDeniedError(BLOCKED)
        tries = await self._store.link_guard(case.tenant_id, case.id)
        now = self._now()
        if tries.blocked:
            raise PermissionDeniedError(BLOCKED)
        if tries.locked_until is not None and now < tries.locked_until:
            raise PermissionDeniedError(LOCKED)
        given = normalise("date", birth_date)
        if not given or given != case.value("patient_dob"):
            await self._store.save_link_guard(wrong_try(tries, now))
            if self._commit is not None:
                await self._commit()
            raise PermissionDeniedError("that date of birth does not match our records")
        if tries.wrong:
            # A right date clears the tries in a row. The day's count stays.
            await self._store.save_link_guard(replace(tries, wrong=0))
        return case.patient_id

    async def _say(self, case: Case, kind: Literal["flag", "info"], text: str) -> None:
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


CORRECTION_LABEL: dict[str, str] = {
    "name": "Name",
    "address": "Address",
    "insurance": "Insurance",
}
"""What the patient may correct on "Confirm your info", in the order shown."""


def clean_corrections(corrections: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    """The corrections the patient typed, trimmed, in a fixed order. Unknown keys and empty
    values are left out."""
    found: list[tuple[str, str]] = []
    for key in CORRECTION_LABEL:
        text = " ".join(corrections.get(key, "").split())[:300]
        if text:
            found.append((key, text))
    return tuple(found)


def wrong_try(tries: LinkGuard, now: datetime) -> LinkGuard:
    """The count after one more wrong date of birth."""
    new_day = tries.day_started is None or now - tries.day_started >= timedelta(days=1)
    today = 1 if new_day else tries.today + 1
    wrong = tries.wrong + 1
    locked_until = tries.locked_until
    if wrong >= MAX_WRONG_BIRTH_DATES:
        locked_until, wrong = now + LOCK_TIME, 0
    return replace(
        tries,
        wrong=wrong,
        today=today,
        day_started=now if new_day else tries.day_started,
        locked_until=locked_until,
        blocked=tries.blocked or today >= MAX_WRONG_IN_A_DAY,
    )


def _purpose(text: str) -> Purpose:
    for purpose in PURPOSES:
        if purpose == text:
            return purpose
    raise NotFoundError("this link is not valid")
