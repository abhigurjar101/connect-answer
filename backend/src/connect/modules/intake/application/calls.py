"""Voice AI calls: to a patient to book the setup, and to a payer for benefits or for the
status of an authorization.

Every call is an outside effect. A person's choice on an open "Needs you" item places it
(Shadow never calls); the engine queues one by itself only when the team member is at
Automatic. A patient is called only with recorded phone consent, inside the client's
contact hours and call hours, and never more than the daily limit to one number. A Medicare
patient is called only as Medicare's supplier call rule allows (42 U.S.C. 1395m(a)(17),
`domain/calls.supplier_call_check`): with written permission on file, about an order already
delivered, or after a delivery in the last 15 months. Otherwise the item stays for a person.

After a call the model proposes what was said; code keeps only what the transcript proves
(`domain/calls.check_result`). A payer call becomes the existing "Record a call" or
"Verified by phone" answer: at Suggest a person confirms it first; at Automatic only a
fully proven result is applied by itself. A patient call that agreed a time asks for it
through the same booking path as the patient's own link, so a person still confirms the
time. The transcript, the recording reference and the values are sealed where they are
kept. Logs carry ids only.
"""

from __future__ import annotations

import asyncio
import builtins
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID

import structlog

from connect.integrations.ports import (
    CallReport,
    NotConnected,
    OutboundCall,
    OutboundVoice,
    OutsideSystemError,
)
from connect.modules.intake.application.engine import Checkpoint, Engine, isolated
from connect.modules.intake.application.ports import (
    Authorizations,
    CallReader,
    Contacts,
    Deliveries,
    IntakeAgent,
    Outside,
    Payers,
    Store,
)
from connect.modules.intake.application.steps import PatientSteps
from connect.modules.intake.domain.authorization import CallRecord, auth_status, current
from connect.modules.intake.domain.calls import (
    PURPOSE_LABEL,
    PURPOSE_OF_REASON,
    SCRIPTS,
    CallPurpose,
    CallResult,
    CallSettings,
    PayerCallFacts,
    Proposed,
    SlotOption,
    Turn,
    VoiceCall,
    address_matches,
    call_opens,
    call_record_values,
    check_result,
    chosen_option,
    clean_call_settings,
    corrected_values,
    day_start,
    dialable,
    identity_matches,
    is_patient,
    masked,
    number_key,
    patient_call_words,
    payer_call_words,
    payer_facts_missing,
    phone_check_values,
    retry_at,
    supplier_call_check,
)
from connect.modules.intake.domain.case import Activity, ActivityKind, Case, Resolution
from connect.modules.intake.domain.contact_hours import zone
from connect.modules.intake.domain.rules import Payer
from connect.modules.intake.domain.setup import SLOT_DAYS, day_words, slots, time_words
from connect.modules.intake.domain.workflow import Settings, SubEmployee, may, slot_rules
from connect.platform.common.errors import (
    ConnectError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

_log = structlog.get_logger()

INTAKE_EMPLOYEE = UUID(int=0)
"""Who applied a result the AI applied by itself."""
SUB: dict[CallPurpose, SubEmployee] = {
    "patient_schedule": "scheduling_assistant",
    "payer_benefits": "eligibility_checker",
    "payer_auth_status": "prior_auth_assistant",
}
OPTIONS = 6
"""How many free setup times a patient call offers."""


class SupplierRuleRefused(ValidationError):
    """Medicare's supplier call rule stops a patient call: the item stays for a person."""


class CallStore(Protocol):
    async def add(self, call: VoiceCall) -> None: ...

    async def save(self, call: VoiceCall) -> None: ...

    async def get(self, tenant_id: UUID, call_id: UUID) -> VoiceCall | None: ...

    async def for_case(self, tenant_id: UUID, case_id: UUID) -> builtins.list[VoiceCall]:
        """Newest first."""
        ...

    async def active(self, tenant_id: UUID) -> builtins.list[VoiceCall]:
        """Calls waiting to be placed or still running, oldest first."""
        ...

    async def placed_since(
        self, tenant_id: UUID, purpose: CallPurpose, key: str, since: datetime
    ) -> int:
        """Calls placed for this purpose to the number with this fingerprint since then."""
        ...

    async def settings(self, tenant_id: UUID) -> CallSettings: ...

    async def save_settings(self, tenant_id: UUID, settings: CallSettings, by: UUID) -> None: ...


class CallActions(Protocol):
    """The existing paths a call's result goes through. The engine and the patient steps
    implement them (`hosts` wires `EngineCallActions`)."""

    async def record_call(self, case: Case, record: CallRecord, *, by: UUID) -> None: ...

    async def resolve(
        self, case: Case, item_id: UUID, resolution: Resolution, *, by: UUID
    ) -> None: ...

    async def request_setup(self, case: Case, *, starts_at: datetime, address: str) -> None: ...

    async def billing(self, case: Case) -> tuple[str, str, str]:
        """The name, NPI and tax ID the order is billed under."""
        ...


class VoiceWords(Protocol):
    """The organization's own default voice script of a use (Messaging's Voice scripts),
    filled with these values; None when it has none, so the built-in words are said.
    `hosts` wires Messaging's `LibraryService`."""

    async def voice_words(
        self, tenant_id: UUID, use: str, values: Mapping[str, str]
    ) -> str | None: ...


class IntakeCalls:
    def __init__(
        self,
        store: Store,
        calls: CallStore,
        *,
        contacts: Contacts,
        payers: Payers,
        authorizations: Authorizations,
        actions: CallActions,
        voice: OutboundVoice | None,
        extractor: CallReader | None,
        deliveries: Deliveries | None = None,
        words: VoiceWords | None = None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._deliveries = deliveries
        self._own_words = words
        self._calls = calls
        self._contacts = contacts
        self._payers = payers
        self._actions = actions
        self._voice = voice
        self._extractor = extractor
        self._auths = authorizations
        self._now = now

    # ---- settings -------------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> CallSettings:
        return await self._calls.settings(tenant_id)

    @property
    def connected(self) -> bool:
        return self._voice is not None

    async def save_settings(
        self, tenant_id: UUID, settings: CallSettings, *, by: UUID, administrator: bool
    ) -> CallSettings:
        if not administrator:
            raise PermissionDeniedError("only an owner or an administrator changes Voice AI calls")
        clean = clean_call_settings(settings)
        await self._calls.save_settings(tenant_id, clean, by)
        return clean

    # ---- the engine's hook ----------------------------------------------------------

    async def offered(self, case: Case, purpose: CallPurpose) -> bool:
        if self._voice is None:
            return False
        if not (await self._calls.settings(case.tenant_id)).on(purpose):
            return False
        if purpose == "payer_auth_status":
            # A status call needs a request the payer can find by its reference.
            found = current(await self._auths.for_case(case.tenant_id, case.id))
            return found is not None and bool(found.reference)
        return True

    async def chosen(self, case: Case, purpose: CallPurpose, *, by: UUID) -> None:
        call = await self.request(case.tenant_id, case.id, purpose, by=by)
        if call.state == "queued" and call.due_at is not None and call.due_at <= self._now():
            await self._place_and_read(call)

    async def automatic(self, case: Case, purpose: CallPurpose) -> None:
        try:
            await self.request(case.tenant_id, case.id, purpose, by=None, case=case)
        except (ValidationError, NotConnected) as error:
            # Nothing is called; the item stays for a person, who sees why.
            kind: ActivityKind = "flag" if isinstance(error, SupplierRuleRefused) else "info"
            await self._say(case, purpose, kind, f"Voice AI did not call: {error}")

    # ---- asking for a call ----------------------------------------------------------

    async def request(
        self,
        tenant_id: UUID,
        case_id: UUID,
        purpose: CallPurpose,
        *,
        by: UUID | None,
        case: Case | None = None,
    ) -> VoiceCall:
        """Queue a call. `by` is the person who chose it, or None for the engine at
        Automatic. Refuses in plain words when it may not go."""
        case = case or await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("the Intake employee is not hired")
        settings = await self._calls.settings(tenant_id)
        if not settings.on(purpose):
            raise ValidationError(
                f"Voice AI calls for '{PURPOSE_LABEL[purpose]}' are switched off in Settings."
            )
        if self._voice is None:
            raise NotConnected("Voice AI calling is not connected yet")
        permission = may(agent.settings.level(SUB[purpose]), "voice_call")
        if permission == "stop":
            await self._say(case, purpose, "shadow", "Shadow: would now call with Voice AI.")
            raise ValidationError("This team member is in Shadow: it makes no calls.")
        if by is None and permission != "act":
            raise ValidationError("calls go by themselves only at Automatic")
        if not await self._item_open(case, purpose):
            raise ValidationError("there is no open item this call would answer")
        for earlier in await self._calls.for_case(tenant_id, case.id):
            if earlier.purpose == purpose and earlier.state in ("queued", "placed"):
                return earlier
        target = await self._target(case, purpose)
        now = self._now()
        call = VoiceCall(
            id=new_id(),
            tenant_id=tenant_id,
            case_id=case.id,
            purpose=purpose,
            state="queued",
            attempt=1,
            to_label=target.label,
            number_key=number_key(tenant_id, target.number),
            script_version=SCRIPTS[purpose].version,
            created_at=now,
            updated_at=now,
            due_at=await self._when(case, purpose, settings, target.number, now),
            requested_by=by,
            to_number=target.number,
            options=target.options,
        )
        await self._calls.add(call)
        who = "A person asked" if by is not None else "The AI at Automatic asked"
        await self._say(
            case, purpose, "info", f"{who} for a Voice AI call: {PURPOSE_LABEL[purpose]}."
        )
        return call

    async def _item_open(self, case: Case, purpose: CallPurpose) -> bool:
        items = await self._store.items(case.tenant_id, case_id=case.id)
        return any(PURPOSE_OF_REASON.get(item.reason) == purpose for item in items)

    async def _when(
        self, case: Case, purpose: CallPurpose, settings: CallSettings, number: str, now: datetime
    ) -> datetime:
        """The first time the call may go: now, or when the hours open, or tomorrow when
        today's calls to this number are used up."""
        agent = await self._store.agent(case.tenant_id)
        assert agent is not None
        tz = agent.settings.time_zone
        hours = (agent.settings.contact_start, agent.settings.contact_end)
        patient = hours if is_patient(purpose) else None
        key = number_key(case.tenant_id, number)
        start = now
        if (
            await self._calls.placed_since(case.tenant_id, purpose, key, day_start(now, tz))
            >= settings.per_day
        ):
            start = day_start(now, tz) + timedelta(days=1, minutes=1)
        opens = call_opens(start, settings, tz, patient_hours=patient)
        return opens or start

    # ---- whom to call and what to say ----------------------------------------------

    async def _target(self, case: Case, purpose: CallPurpose) -> _Target:
        agent = await self._store.agent(case.tenant_id)
        if agent is None:
            raise NotFoundError("the Intake employee is not hired")
        if is_patient(purpose):
            return await self._patient_target(case, agent)
        return await self._payer_target(case, purpose)

    async def _patient_target(self, case: Case, agent: IntakeAgent) -> _Target:
        if case.patient_id is None:
            raise ValidationError("the order has no patient yet")
        person = await self._contacts.get(case.tenant_id, case.patient_id)
        consent = await self._contacts.consent(case.tenant_id, case.patient_id)
        if person is None or not person.active or person.do_not_contact:
            raise ValidationError("this patient may not be contacted")
        if not consent.call:
            raise ValidationError("no phone consent is recorded for this patient")
        await self._supplier_rule(case, case.patient_id, consent.written_call_permission)
        number = dialable(person.phone or person.mobile or consent.phone)
        if not number:
            raise ValidationError("the patient has no 10-digit phone number on file")
        if "setup" in agent.settings.patient_steps_off:
            raise ValidationError("this client does not let patients pick a setup time")
        options = await self._options(case, agent)
        if not options:
            raise ValidationError("there are no free setup times to offer")
        return _Target(
            number=number,
            label=f"Patient {masked(number)}",
            options=options,
            rehearsal={
                "name": person.label,
                "dob": person.dob,
                "address": f"{person.address} {person.zip}".strip(),
            },
        )

    async def _supplier_rule(self, case: Case, patient_id: UUID, written: bool) -> None:
        """Medicare's supplier call rule (`domain/calls.supplier_call_check`), checked when
        a patient call is queued and again right before it is dialed. A Medicare
        beneficiary is a patient whose order's payer is marked Medicare on the Payers
        screen, the flag the rest of Intake uses."""
        payer = await self._payer(case)
        medicare = payer is not None and payer.medicare
        delivered = (
            await self._deliveries.delivered(case.tenant_id, patient_id)
            if medicare and self._deliveries is not None
            else []
        )
        found = supplier_call_check(
            medicare=medicare,
            written_permission=written,
            order_id=case.order_id,
            delivered=delivered,
            now=self._now(),
        )
        if not found.allowed:
            raise SupplierRuleRefused(found.reason)

    async def _options(self, case: Case, agent: IntakeAgent) -> tuple[SlotOption, ...]:
        now = self._now()
        taken = await self._store.taken_slots(
            case.tenant_id, now, now + timedelta(days=SLOT_DAYS + 31)
        )
        tz = agent.settings.time_zone
        return tuple(
            SlotOption(
                slot.starts_at,
                slot.ends_at,
                f"{day_words(slot.starts_at, tz)}, {time_words(slot.starts_at, slot.ends_at, tz)}",
            )
            for slot in slots(now, slot_rules(agent.settings), taken)[:OPTIONS]
        )

    async def _payer(self, case: Case) -> Payer | None:
        return next(
            (p for p in await self._payers.all(case.tenant_id) if p.payer_id == case.payer_id),
            None,
        )

    async def _payer_target(self, case: Case, purpose: CallPurpose) -> _Target:
        payer = await self._payer(case)
        if payer is None:
            raise ValidationError("the order has no payer yet")
        number = dialable(payer.phone)
        if not number:
            raise ValidationError(
                f"add a 10-digit phone number for {payer.name} on the Payers screen"
            )
        facts = await self._payer_facts(case, purpose, payer)
        missing = payer_facts_missing(purpose, facts)
        if missing:
            raise ValidationError("the call needs " + ", ".join(missing))
        return _Target(number=number, label=f"{payer.name} {payer.phone}".strip(), facts=facts)

    async def _payer_facts(self, case: Case, purpose: CallPurpose, payer: Payer) -> PayerCallFacts:
        practice, npi, tax_id = await self._actions.billing(case)
        order = (
            await self._store.get_order(case.tenant_id, case.order_id) if case.order_id else None
        )
        reference = ""
        if purpose == "payer_auth_status":
            found = current(await self._auths.for_case(case.tenant_id, case.id))
            reference = found.reference if found is not None else ""
        return PayerCallFacts(
            practice=practice,
            npi=npi,
            tax_id=tax_id,
            member_id=case.value("member_id"),
            member_name=" ".join(
                part
                for part in (case.written("patient_first_name"), case.written("patient_last_name"))
                if part
            ),
            member_dob=case.value("patient_dob"),
            hcpcs=tuple(sorted(order.codes)) if order is not None else (),
            reference=reference,
            ivr_notes=payer.notes,
        )

    # ---- placing --------------------------------------------------------------------

    async def _place(self, call: VoiceCall) -> VoiceCall:
        """Place a queued call whose time has come. Every gate is checked again: the
        consent, the hours and the daily limit may have changed since it was queued."""
        voice = self._voice
        case = await self._store.get_case(call.tenant_id, call.case_id)
        agent = await self._store.agent(call.tenant_id)
        now = self._now()
        if voice is None or case is None or agent is None:
            return await self._end(call, "cancelled", "Voice AI calling is not connected.")
        settings = await self._calls.settings(call.tenant_id)
        if not settings.on(call.purpose) or case.state in ("done", "closed"):
            return await self._end(call, "cancelled", "Not made: switched off or order finished.")
        if not await self._item_open(case, call.purpose):
            return await self._end(call, "cancelled", "Not made: the item was already answered.")
        try:
            target = await self._target(case, call.purpose)
        except ValidationError as error:
            if isinstance(error, SupplierRuleRefused):
                await self._say(case, call.purpose, "flag", f"Voice AI did not call: {error}")
            return await self._end(call, "cancelled", f"Not made: {error}")
        due = await self._when(case, call.purpose, settings, target.number, now)
        if due > now:
            saved = replace(call, due_at=due, updated_at=now)
            await self._calls.save(saved)
            return saved
        opening, voicemail = await self._patient_scripts(call, agent.settings)
        first, told = self._words(
            call.purpose, agent.settings, target, opening=opening, voicemail=voicemail
        )
        outbound = OutboundCall(
            to=target.number,
            first_message=first,
            instructions=told,
            reference=str(call.id),
            phone_number_id=settings.caller_number_id,
            metadata={"purpose": call.purpose, "script": call.script_version},
            rehearsal=target.rehearsal,
        )
        try:
            provider_id = await asyncio.to_thread(voice.start, outbound)
        except (ConnectError, OutsideSystemError) as error:
            _log.warning("intake.call_not_placed", call=str(call.id), error=type(error).__name__)
            return await self._unanswered(
                replace(call, to_number=target.number, options=target.options),
                "failed",
                "The call could not be placed.",
            )
        placed = replace(
            call,
            state="placed",
            placed_at=now,
            due_at=None,
            provider_call_id=provider_id,
            to_number=target.number,
            to_label=target.label,
            number_key=number_key(call.tenant_id, target.number),
            options=target.options,
            updated_at=now,
        )
        await self._calls.save(placed)
        await self._say(case, call.purpose, "done", f"Voice AI is calling: {call.to_label}.")
        _log.info("intake.call_placed", call=str(call.id), purpose=call.purpose)
        return placed

    async def _place_and_read(self, call: VoiceCall) -> None:
        """Place the call, then read it once at once: a short call, or the simulator, is
        finished by then; a running call is read again on the next pass."""
        placed = await self._place(call)
        if placed.state == "placed":
            await self._read(placed)

    async def _patient_scripts(self, call: VoiceCall, settings: Settings) -> tuple[str, str]:
        """The organization's own opening and voicemail for a patient call, or empty. Only
        the organization's name and number go in: nothing about the patient, who has not
        said who they are yet. A script that cannot be read never stops the call."""
        if self._own_words is None or not is_patient(call.purpose):
            return "", ""
        values = {
            "organization_name": settings.practice_name,
            "organization_phone": settings.callback_phone,
            "callback_number": settings.callback_phone,
        }
        try:
            opening = await self._own_words.voice_words(call.tenant_id, "outbound_call", values)
            voicemail = await self._own_words.voice_words(call.tenant_id, "voicemail", values)
        except ConnectError as error:
            _log.warning("intake.call_script_unread", error=type(error).__name__)
            return "", ""
        return opening or "", voicemail or ""

    def _words(
        self,
        purpose: CallPurpose,
        settings: Settings,
        target: _Target,
        *,
        opening: str = "",
        voicemail: str = "",
    ) -> tuple[str, str]:
        practice = settings.practice_name
        if is_patient(purpose):
            return patient_call_words(
                practice=practice,
                callback=settings.callback_phone,
                options=target.options,
                opening=opening,
                voicemail=voicemail,
            )
        assert target.facts is not None
        return payer_call_words(purpose, target.facts)

    # ---- the background pass ------------------------------------------------------

    async def collect(self, tenant_id: UUID, *, checkpoint: Checkpoint | None = None) -> int:
        """Place the calls whose time has come and read the ones still running. Each call
        is its own unit (`engine.isolated`): one that fails is taken back and the others
        go on."""
        done = 0
        now = self._now()
        for call in await self._calls.active(tenant_id):

            async def unit(call: VoiceCall = call) -> bool:
                if call.state == "queued" and (call.due_at is None or call.due_at <= now):
                    await self._place_and_read(call)
                    return True
                return call.state == "placed" and await self._read(call)

            if await isolated(checkpoint, "voice_call", call.id, unit):
                done += 1
        return done

    async def _read(self, call: VoiceCall) -> bool:
        voice = self._voice
        if voice is None:
            return False
        try:
            report = await asyncio.to_thread(voice.report, call.provider_call_id)
        except (ConnectError, OutsideSystemError) as error:
            _log.warning("intake.call_unread", call=str(call.id), error=type(error).__name__)
            return False
        if report.progress == "in_progress":
            return False
        if report.progress in ("no_answer", "failed"):
            words = "No answer." if report.progress == "no_answer" else "The call failed."
            await self._unanswered(call, report.progress, words)
            return True
        await self.finished(call, report)
        return True

    async def _unanswered(self, call: VoiceCall, state: str, words: str) -> VoiceCall:
        """An unanswered or failed call: tried again per the client's policy, then a
        person's job."""
        now = self._now()
        ended = replace(
            call,
            state="no_answer" if state == "no_answer" else "failed",
            ended_at=now,
            due_at=None,
            outcome=words,
            updated_at=now,
        )
        await self._calls.save(ended)
        settings = await self._calls.settings(call.tenant_id)
        again = retry_at(call.attempt, settings, now)
        case = await self._store.get_case(call.tenant_id, call.case_id)
        if case is None:
            return ended
        if again is None:
            await self._say(
                case,
                call.purpose,
                "flag",
                f"Voice AI could not reach {call.to_label} after {call.attempt} "
                f"tr{'ies' if call.attempt != 1 else 'y'}. A person needs to call.",
            )
            return ended
        await self._calls.add(
            replace(
                call,
                id=new_id(),
                state="queued",
                attempt=call.attempt + 1,
                due_at=again,
                placed_at=None,
                ended_at=None,
                provider_call_id="",
                outcome="",
                created_at=now,
                updated_at=now,
            )
        )
        await self._say(case, call.purpose, "info", f"{words} Voice AI will try again.")
        return ended

    async def _end(self, call: VoiceCall, state: str, words: str) -> VoiceCall:
        ended = replace(call, state="cancelled", due_at=None, outcome=words, updated_at=self._now())
        await self._calls.save(ended)
        return ended

    # ---- what the call came to -----------------------------------------------------

    async def finished(self, call: VoiceCall, report: CallReport) -> VoiceCall:
        """A call that ended with a conversation: the transcript is kept sealed, the model
        proposes the values, code checks them, and the result is applied or goes to a
        person."""
        now = self._now()
        turns = tuple(Turn(line.speaker, line.text[:4000]) for line in report.lines[:400])
        script = SCRIPTS[call.purpose]
        proposed: list[Proposed] = []
        problems: list[str] = []
        if self._extractor is None:
            problems.append("No AI is connected to read calls. Read the transcript.")
        else:
            try:
                proposed = await asyncio.to_thread(
                    self._extractor.extract,
                    purpose=call.purpose,
                    lines=turns,
                    fields=script.fields,
                )
            except OutsideSystemError:
                problems.append("The AI could not read the call. Read the transcript.")
        result = check_result(call.purpose, turns, proposed)
        if problems:
            result = replace(result, problems=(*result.problems, *problems))
        if is_patient(call.purpose):
            result = await self._patient_checks(call, result)
        answered = replace(
            call,
            state="answered",
            ended_at=now,
            turns=turns,
            recording=report.recording,
            result=result,
            outcome="Answered. Every value is proven."
            if result.proven
            else "Answered. Some values are not proven.",
            updated_at=now,
        )
        await self._calls.save(answered)
        return await self._decide(answered)

    async def _patient_checks(self, call: VoiceCall, result: CallResult) -> CallResult:
        """Code compares what the patient said with the record: name and date of birth
        first; on a mismatch nothing else counts."""
        case = await self._store.get_case(call.tenant_id, call.case_id)
        person = (
            await self._contacts.get(call.tenant_id, case.patient_id)
            if case is not None and case.patient_id is not None
            else None
        )
        problems = list(result.problems)
        if person is None or not identity_matches(
            result, first=person.first_name, last=person.last_name, dob=person.dob
        ):
            return replace(
                result,
                problems=(
                    "The name or date of birth said does not match the record. Nothing was "
                    "booked; a person should call the patient.",
                    *problems,
                ),
            )
        if result.value("chosen_time") and chosen_option(result, call.options) is None:
            problems.append("The time agreed is not one of the times offered.")
        said = result.value("address")
        if not said or not address_matches(said, street=person.address, zip_code=person.zip):
            problems.append("The address said does not match the address on file.")
        return replace(result, problems=tuple(dict.fromkeys(problems)))

    async def _decide(self, call: VoiceCall) -> VoiceCall:
        case = await self._store.get_case(call.tenant_id, call.case_id)
        agent = await self._store.agent(call.tenant_id)
        if case is None or agent is None:
            return call
        level = agent.settings.level(SUB[call.purpose])
        permission = may(level, "voice_call")
        # A patient's time is only a request a person confirms, as from the link; a payer
        # result changes the order, so it applies by itself only at Automatic.
        by_itself = permission != "stop" if is_patient(call.purpose) else permission == "act"
        if call.result.proven and by_itself:
            try:
                await self._apply(case, call, {}, by=INTAKE_EMPLOYEE)
            except (ValidationError, ConnectError) as error:
                return await self._to_person(case, call, f"It could not be applied: {error}")
            applied = replace(call, review="applied", updated_at=self._now())
            await self._calls.save(applied)
            await self._say(
                case, call.purpose, "done", f"Voice AI call applied: {PURPOSE_LABEL[call.purpose]}."
            )
            return applied
        why = (
            "Every value is proven. Confirm it to apply it."
            if call.result.proven
            else " ".join(call.result.problems)
        )
        return await self._to_person(case, call, why)

    async def _to_person(self, case: Case, call: VoiceCall, why: str) -> VoiceCall:
        open_call = replace(call, review="open", updated_at=self._now())
        await self._calls.save(open_call)
        await self._say(
            case,
            call.purpose,
            "flag",
            f"Check the Voice AI call ({PURPOSE_LABEL[call.purpose]}) under Calls.",
        )
        del why  # the reasons are on the call, sealed; the activity line carries none
        return open_call

    async def _apply(
        self, case: Case, call: VoiceCall, corrected: dict[str, str], *, by: UUID
    ) -> None:
        when = call.ended_at or self._now()
        if call.purpose == "payer_auth_status":
            values = call_record_values(call.result, corrected)
            units = values["units"].strip()
            if units and not units.isdigit():
                raise ValidationError("approved units must be a whole number")
            record = CallRecord(
                called_at=when,
                contact=values["contact"],
                reference=values["reference"],
                outcome=auth_status(values["outcome"] or "pending"),
                note=f"Voice AI call {call.id}.",
                number=values["number"],
                starts=values["starts"],
                ends=values["ends"],
                units=int(units) if units else None,
                reason=values["reason"],
                asked_for=values["asked_for"],
            )
            await self._actions.record_call(case, record, by=by)
            return
        if call.purpose == "payer_benefits":
            agent = await self._store.agent(case.tenant_id)
            assert agent is not None
            day = when.astimezone(zone(agent.settings.time_zone)).date().isoformat()
            item = next(
                (
                    i
                    for i in await self._store.items(case.tenant_id, case_id=case.id)
                    if i.reason == "insurance_problem"
                ),
                None,
            )
            if item is None:
                raise ValidationError("the insurance item was already answered")
            await self._actions.resolve(
                case,
                item.id,
                Resolution("phone_verified", phone_check_values(call.result, corrected, day)),
                by=by,
            )
            return
        option = chosen_option(call.result, call.options)
        if "chosen_time" in corrected:
            option = _offered(call.options, corrected["chosen_time"])
        if option is None:
            raise ValidationError("choose one of the times offered")
        person = (
            await self._contacts.get(case.tenant_id, case.patient_id) if case.patient_id else None
        )
        address = (
            " ".join(
                part for part in (person.address, person.city, person.state, person.zip) if part
            )
            if person is not None
            else ""
        )
        await self._actions.request_setup(case, starts_at=option.starts_at, address=address)

    # ---- what a person does -------------------------------------------------------

    async def for_case(self, tenant_id: UUID, case_id: UUID) -> builtins.list[VoiceCall]:
        return await self._calls.for_case(tenant_id, case_id)

    async def confirm(
        self, tenant_id: UUID, call_id: UUID, *, by: UUID, values: dict[str, str]
    ) -> VoiceCall:
        """A person confirms the result, with their corrections over it, and it goes
        through the existing path. Corrections are checked there like a person's own
        answer."""
        call = await self._open(tenant_id, call_id)
        case = await self._store.get_case(tenant_id, call.case_id)
        if case is None:
            raise NotFoundError("case not found")
        if is_patient(call.purpose) and not identity_matches(
            call.result, **(await self._identity(case))
        ):
            raise ValidationError(
                "the patient's identity was not confirmed on the call; call the patient instead"
            )
        corrected = corrected_values(call.purpose, values)
        changed = {k: v for k, v in corrected.items() if v != call.result.value(k)}
        heard = chosen_option(call.result, call.options)
        picked = changed.get("chosen_time")
        if picked is not None and heard is not None and _offered(call.options, picked) == heard:
            # The screen sends the time it shows as its start: the same time, not a change.
            del changed["chosen_time"]
        await self._apply(case, call, changed, by=by)
        saved = replace(
            call,
            review="corrected" if changed else "confirmed",
            decided_by=by,
            corrected=changed,
            updated_at=self._now(),
        )
        await self._calls.save(saved)
        await self._say(
            case,
            call.purpose,
            "info",
            f"A person {'corrected' if changed else 'confirmed'} a Voice AI call.",
        )
        return saved

    async def _identity(self, case: Case) -> dict[str, str]:
        person = (
            await self._contacts.get(case.tenant_id, case.patient_id) if case.patient_id else None
        )
        if person is None:
            return {"first": "", "last": "", "dob": ""}
        return {"first": person.first_name, "last": person.last_name, "dob": person.dob}

    async def discard(self, tenant_id: UUID, call_id: UUID, *, by: UUID) -> VoiceCall:
        call = await self._open(tenant_id, call_id)
        saved = replace(call, review="discarded", decided_by=by, updated_at=self._now())
        await self._calls.save(saved)
        case = await self._store.get_case(tenant_id, call.case_id)
        if case is not None:
            await self._say(case, call.purpose, "info", "A person discarded a Voice AI call.")
        return saved

    async def cancel(self, tenant_id: UUID, call_id: UUID, *, by: UUID) -> VoiceCall:
        call = await self._calls.get(tenant_id, call_id)
        if call is None:
            raise NotFoundError("call not found")
        if call.state != "queued":
            raise ValidationError("only a call still waiting can be stopped")
        del by
        return await self._end(call, "cancelled", "Stopped by a person.")

    async def _open(self, tenant_id: UUID, call_id: UUID) -> VoiceCall:
        call = await self._calls.get(tenant_id, call_id)
        if call is None:
            raise NotFoundError("call not found")
        if call.review != "open":
            raise ValidationError("this call's result was already decided")
        return call

    async def _say(self, case: Case, purpose: CallPurpose, kind: ActivityKind, text: str) -> None:
        await self._store.add_activity(
            Activity(
                id=new_id(),
                tenant_id=case.tenant_id,
                case_id=case.id,
                at=self._now(),
                sub=SUB[purpose],
                kind=kind,
                text=text[:500],
            )
        )


@dataclass(frozen=True, slots=True)
class _Target:
    """Whom a call goes to and what it may carry."""

    number: str
    label: str
    options: tuple[SlotOption, ...] = ()
    facts: PayerCallFacts | None = None
    rehearsal: dict[str, str] = field(default_factory=dict[str, str])


class EngineCallActions:
    """`CallActions` on the existing paths: the engine's "Record a call" and its answer to
    an item, and the patient steps' booking request, the same one the patient's link
    makes."""

    def __init__(self, store: Store, engine: Engine, steps: PatientSteps) -> None:
        self._store = store
        self._engine = engine
        self._steps = steps

    async def _agent(self, tenant_id: UUID) -> IntakeAgent:
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("the Intake employee is not hired")
        return agent

    async def record_call(self, case: Case, record: CallRecord, *, by: UUID) -> None:
        await self._engine.record_call(case.tenant_id, case.id, record, by=by)

    async def resolve(self, case: Case, item_id: UUID, resolution: Resolution, *, by: UUID) -> None:
        await self._engine.resolve(case.tenant_id, item_id, resolution, by=by)

    async def request_setup(self, case: Case, *, starts_at: datetime, address: str) -> None:
        agent = await self._agent(case.tenant_id)
        await self._steps.request_setup(
            agent, case, kind="home", starts_at=starts_at, address=address, reminder=True
        )

    async def billing(self, case: Case) -> tuple[str, str, str]:
        agent = await self._agent(case.tenant_id)
        branch = await self._engine.billing_provider(agent, case)
        return branch.name or agent.settings.practice_name, branch.npi, branch.tax_id


def wire_calls(
    engine: Engine,
    store: Store,
    calls: CallStore,
    outside: Outside,
    *,
    contacts: Contacts,
    deliveries: Deliveries | None = None,
    words: VoiceWords | None = None,
    now: Callable[[], datetime] = utcnow,
) -> IntakeCalls:
    """The calls service on the engine's own paths, set on the engine so its items offer
    the calls."""
    service = IntakeCalls(
        store,
        calls,
        contacts=contacts,
        payers=engine.payers,
        authorizations=engine.auths,
        actions=EngineCallActions(store, engine, PatientSteps(store, engine, outside, now=now)),
        voice=outside.voice,
        extractor=outside.call_reader,
        deliveries=deliveries,
        words=words,
        now=now,
    )
    engine.calls = service
    return service


def _offered(options: Sequence[SlotOption], text: str) -> SlotOption | None:
    """The offered time a person picked: its start as an ISO time, or its words."""
    try:
        when = datetime.fromisoformat(text.strip())
    except ValueError:
        return next((o for o in options if o.words == text.strip()), None)
    return next((o for o in options if o.starts_at == when), None)
