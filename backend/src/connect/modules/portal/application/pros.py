"""The professionals' portal: signing a doctor or a facility's person in with a code, what
they see and do, and the portal as the organization's people work it."""

from __future__ import annotations

import asyncio
import io
import zipfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import structlog

from connect.integrations.ports import Captcha, OutsideSystemError
from connect.modules.portal.application.links import SecureLinkService
from connect.modules.portal.application.ports import DocumentView, FileView
from connect.modules.portal.application.pro_ports import (
    ComplianceView,
    DoctorView,
    MemberView,
    OrganizationIndex,
    OtherOrganization,
    ProHome,
    ProNeedsYou,
    ProOrder,
    ProPaper,
    ProPatient,
    ProRecords,
    ProSender,
    ProSignedIn,
    ProStarted,
    ProStore,
    Raised,
    ShareRecipients,
    SignItem,
)
from connect.modules.portal.domain.links import clean_days, new_token, token_hash
from connect.modules.portal.domain.pros import (
    INVITE_RECORD,
    MAX_BATCH,
    MAX_NOTE,
    MAX_PIN_FAILURES,
    MAX_UPLOAD,
    NEEDS_YOU_DECLINED,
    NEEDS_YOU_PROFILE,
    NEEDS_YOU_RESULT,
    NOT_A_DOCTOR,
    PIN_LOCK,
    PIN_LOCKED,
    PIN_NEEDED,
    PIN_WRONG,
    PRO_INVITE,
    PRO_KINDS,
    RECORD_PROFILE,
    RECORD_SHARE,
    RECORD_SIGN,
    Activity,
    ChallengePurpose,
    Member,
    ProChallenge,
    ProfileRequest,
    ProKind,
    ProRequestStatus,
    ProSession,
    ProSettings,
    Share,
    SignRequest,
    SignStatus,
    check_decided,
    clean_name,
    clean_pin,
    clean_profile,
    clean_reason,
    directory_key,
    pin_hash,
    pin_matches,
)
from connect.modules.portal.domain.requests import clean_kinds
from connect.modules.portal.domain.sign_in import (
    CAPTCHA,
    CODE_DONE,
    CODE_LIFE,
    RESEND_AFTER,
    SENT,
    SESSION_ENDED,
    SESSION_IDLE,
    SESSION_LONGEST,
    WRONG_CODE,
    address_of,
    code_hash,
    lock_reason,
    masked,
    new_code,
    send_refusal,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnauthorizedError,
    ValidationError,
)
from connect.platform.common.time import utcnow

log = structlog.get_logger(__name__)

MAX_PAGE = 200
CLOSED_ORDER = frozenset({"done", "cancelled"})
RECENT = timedelta(days=90)
ALLOWED_RESULT_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg", "image/tiff"})


class KeptRefusal(ValidationError):
    """A wrong PIN or code: refused, and counted all the same (the caller commits)."""


def _kind(value: str) -> ProKind:
    for kind in PRO_KINDS:
        if kind == value:
            return kind
    raise ValidationError("choose a doctor or a facility or lab")


class ProSignIn:
    """A professional signs in with a phone or email they are on file with, the CAPTCHA and
    a code. The answer is the same whether or not anything matched."""

    def __init__(
        self,
        store: ProStore,
        sender: ProSender | None,
        links: SecureLinkService,
        *,
        captcha: Captcha | None = None,
        index: OrganizationIndex | None = None,
        show_codes: bool = False,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._sender = sender
        self._links = links
        self._captcha = captcha
        self._index = index
        self._show_codes = show_codes
        self._now = now
        self._new_id = new_id

    @property
    def captcha_name(self) -> str:
        return self._captcha.name if self._captcha is not None else ""

    @property
    def captcha_key(self) -> str:
        return self._captcha.site_key if self._captcha is not None else ""

    async def _human(self, tenant_id: UUID, token: str, caller: str, caller_print: bytes) -> None:
        captcha = self._captcha
        if captcha is None:
            return
        try:
            good = await asyncio.to_thread(lambda: captcha.verify(token=token, caller=caller))
        except OutsideSystemError:
            log.warning("pro_portal.captcha_unavailable", tenant_id=str(tenant_id))
            return
        if not good:
            await self._store.add_event(
                tenant_id,
                address=None,
                caller=caller_print,
                outcome="captcha_failed",
                at=self._now(),
            )
            raise ValidationError(CAPTCHA)

    async def _member_for(self, tenant_id: UUID, kind: str, lookup: bytes) -> Member | None:
        for member in await self._store.members_by_address(tenant_id, kind, lookup):
            if member.enabled and member.tenant_id == tenant_id:
                return member
        return None

    async def start(
        self,
        tenant_id: UUID,
        *,
        kind: str,
        address: str,
        captcha: str,
        caller: str,
        purpose: ChallengePurpose = "sign_in",
        link_id: UUID | None = None,
    ) -> ProStarted:
        address_kind, wanted = address_of(kind, address)
        now = self._now()
        caller_print = await self._store.fingerprint(tenant_id, "caller", caller)
        await self._human(tenant_id, captcha, caller, caller_print)
        lookup = await self._store.fingerprint(tenant_id, address_kind, wanted)
        refused = send_refusal(await self._store.counts(tenant_id, lookup, caller_print, now), now)
        if refused:
            raise ConflictError(refused)
        member = await self._member_for(tenant_id, address_kind, lookup)
        return await self._challenge(
            tenant_id, member, address_kind, wanted, lookup, caller_print, purpose, link_id
        )

    async def _challenge(
        self,
        tenant_id: UUID,
        member: Member | None,
        address_kind: str,
        wanted: str,
        lookup: bytes,
        caller_print: bytes,
        purpose: ChallengePurpose,
        link_id: UUID | None,
    ) -> ProStarted:
        now = self._now()
        challenge_id = self._new_id()
        code = new_code()
        await self._store.add_challenge(
            ProChallenge(
                id=challenge_id,
                tenant_id=tenant_id,
                purpose=purpose,
                address_kind=address_kind,
                address_lookup=lookup,
                code_hash=code_hash(challenge_id, code),
                created_at=now,
                expires_at=now + CODE_LIFE,
                sent_at=now,
                member_id=member.id if member is not None else None,
                link_id=link_id,
            )
        )
        sent = False
        if member is not None and self._sender is not None:
            sent = await self._sender.send_code(
                tenant_id, member.id, address_kind, wanted, code, challenge_id, 0
            )
        await self._store.add_event(
            tenant_id,
            address=lookup,
            caller=caller_print,
            outcome="sent" if sent else "no_match",
            at=now,
        )
        return ProStarted(
            challenge_id=challenge_id,
            sent_to=masked(address_kind, wanted),  # type: ignore[arg-type]
            resend_after_seconds=int(RESEND_AFTER.total_seconds()),
            message=SENT,
            local_code=code if sent and self._show_codes else "",
        )

    async def start_from_invite(
        self, tenant_id: UUID, *, token: str, captcha: str, caller: str
    ) -> ProStarted:
        """An invitation link: the code goes to the member's mobile (else email)."""
        link = await self._links.open(tenant_id, token, PRO_INVITE)
        member = await self._store.get_member(tenant_id, link.record_id)
        if member is None or not member.enabled:
            raise ConflictError("This link no longer works. Please call the office.")
        kind = "text" if member.mobile else "email"
        return await self.start(
            tenant_id,
            kind=kind,
            address=member.mobile or member.email,
            captcha=captcha,
            caller=caller,
            link_id=link.id,
        )

    async def resend(
        self, tenant_id: UUID, challenge_id: UUID, *, address: str, caller: str
    ) -> ProStarted:
        found = await self._store.get_challenge(tenant_id, challenge_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError(CODE_DONE)
        now = self._now()
        if found.used_at is not None or now - found.created_at > CODE_LIFE * 3:
            raise ConflictError(CODE_DONE)
        if now - found.sent_at < RESEND_AFTER:
            raise ConflictError("Please wait a minute before asking for a new code.")
        kind, wanted = address_of(found.address_kind, address)
        lookup = await self._store.fingerprint(tenant_id, kind, wanted)
        if lookup != found.address_lookup:
            raise ValidationError("give the same phone or email as before")
        caller_print = await self._store.fingerprint(tenant_id, "caller", caller)
        refused = send_refusal(await self._store.counts(tenant_id, lookup, caller_print, now), now)
        if refused:
            raise ConflictError(refused)
        code = new_code()
        again = replace(
            found,
            code_hash=code_hash(found.id, code),
            expires_at=now + CODE_LIFE,
            sent_at=now,
            send_count=found.send_count + 1,
            tries=0,
        )
        await self._store.save_challenge(again)
        sent = False
        if found.member_id is not None and self._sender is not None:
            sent = await self._sender.send_code(
                tenant_id, found.member_id, kind, wanted, code, found.id, again.send_count - 1
            )
        await self._store.add_event(
            tenant_id,
            address=lookup,
            caller=caller_print,
            outcome="sent" if sent else "no_match",
            at=now,
        )
        return ProStarted(
            challenge_id=found.id,
            sent_to=masked(kind, wanted),
            resend_after_seconds=int(RESEND_AFTER.total_seconds()),
            message=SENT,
            local_code=code if sent and self._show_codes else "",
        )

    async def _right_code(
        self, tenant_id: UUID, challenge_id: UUID, code: str, caller: str, purpose: str
    ) -> tuple[ProChallenge, bytes]:
        found = await self._store.get_challenge(tenant_id, challenge_id)
        if found is None or found.tenant_id != tenant_id or found.purpose != purpose:
            raise NotFoundError(CODE_DONE)
        now = self._now()
        caller_print = await self._store.fingerprint(tenant_id, "caller", caller)
        locked = lock_reason(
            await self._store.counts(tenant_id, found.address_lookup, caller_print, now), now
        )
        if locked:
            raise ConflictError(locked)
        usable = found.used_at is None and now < found.expires_at and found.tries < 5
        if not usable:
            raise ConflictError(CODE_DONE)
        right = found.member_id is not None and code_hash(found.id, code) == found.code_hash
        if not right:
            await self._store.save_challenge(replace(found, tries=found.tries + 1))
            await self._store.add_event(
                tenant_id,
                address=found.address_lookup,
                caller=caller_print,
                outcome="wrong_code",
                at=now,
            )
            raise KeptRefusal(WRONG_CODE)
        await self._store.save_challenge(replace(found, used_at=now))
        return found, caller_print

    async def verify(
        self, tenant_id: UUID, challenge_id: UUID, *, code: str, caller: str
    ) -> ProSignedIn:
        found, caller_print = await self._right_code(
            tenant_id, challenge_id, code, caller, "sign_in"
        )
        now = self._now()
        member = await self._store.get_member(tenant_id, found.member_id or uuid4())
        if member is None or not member.enabled:
            raise UnauthorizedError(SESSION_ENDED)
        if found.link_id is not None:
            await self._links.use(tenant_id, found.link_id)
        member = replace(member, last_sign_in_at=now)
        await self._store.save_member(member)
        key = ""
        if member.kind == "doctor" and member.npi:
            address = member.mobile if found.address_kind == "text" else member.email
            key = directory_key(member.npi, found.address_kind, address)
            if self._index is not None and self._index.enabled:
                await self._index.note(tenant_id, key)
        token = new_token()
        session = ProSession(
            id=self._new_id(),
            tenant_id=tenant_id,
            member_id=member.id,
            token_hash=token_hash(token),
            created_at=now,
            last_seen_at=now,
            expires_at=now + SESSION_LONGEST,
            directory_key=key,
        )
        await self._store.add_session(session)
        await self._store.add_event(
            tenant_id,
            address=found.address_lookup,
            caller=caller_print,
            outcome="signed_in",
            at=now,
        )
        await self._store.add_activity(Activity(tenant_id, member.id, "signed_in", now))
        return ProSignedIn(token, session, member)

    async def session(self, tenant_id: UUID, token: str) -> tuple[ProSession, Member]:
        if not token:
            raise UnauthorizedError(SESSION_ENDED)
        found = await self._store.session_by_token(tenant_id, token_hash(token))
        now = self._now()
        if found is None or found.tenant_id != tenant_id or not found.alive(now, SESSION_IDLE):
            raise UnauthorizedError(SESSION_ENDED)
        member = await self._store.get_member(tenant_id, found.member_id)
        if member is None or not member.enabled:
            await self._store.save_session(replace(found, ended_at=now))
            raise UnauthorizedError(SESSION_ENDED)
        touched = replace(found, last_seen_at=now)
        await self._store.save_session(touched)
        return touched, member

    async def end(self, tenant_id: UUID, token: str) -> None:
        if not token:
            return
        found = await self._store.session_by_token(tenant_id, token_hash(token))
        if found is not None and found.ended_at is None:
            await self._store.save_session(replace(found, ended_at=self._now()))

    # ---- the signing PIN ---------------------------------------------------------------

    async def set_pin(self, member: Member, pin: str) -> Member:
        """The first PIN, chosen once signed in. A PIN already set is changed only after a
        one-time code (`reset_pin`)."""
        if member.kind != "doctor":
            raise PermissionDeniedError(NOT_A_DOCTOR)
        if member.has_pin:
            raise ConflictError("your PIN is set; to change it, ask for a code to reset it")
        return await self._save_pin(member, pin)

    async def _save_pin(self, member: Member, pin: str) -> Member:
        now = self._now()
        changed = replace(
            member,
            pin_hash=pin_hash(clean_pin(pin)),
            pin_set_at=now,
            pin_failures=0,
            pin_locked_until=None,
            updated_at=now,
        )
        await self._store.save_member(changed)
        await self._store.add_activity(Activity(member.tenant_id, member.id, "pin_set", now))
        return changed

    async def start_pin_reset(self, member: Member, *, channel: str, caller: str) -> ProStarted:
        """A code to the member's own phone or email, to choose a new PIN."""
        if member.kind != "doctor":
            raise PermissionDeniedError(NOT_A_DOCTOR)
        address = member.mobile if channel == "text" else member.email
        if not address:
            raise ValidationError("there is no such phone or email on file for you")
        kind, wanted = address_of(channel, address)
        tenant_id = member.tenant_id
        now = self._now()
        caller_print = await self._store.fingerprint(tenant_id, "caller", caller)
        lookup = await self._store.fingerprint(tenant_id, kind, wanted)
        refused = send_refusal(await self._store.counts(tenant_id, lookup, caller_print, now), now)
        if refused:
            raise ConflictError(refused)
        return await self._challenge(
            tenant_id, member, kind, wanted, lookup, caller_print, "pin_reset", None
        )

    async def reset_pin(
        self, member: Member, challenge_id: UUID, *, code: str, pin: str, caller: str
    ) -> Member:
        found, _ = await self._right_code(member.tenant_id, challenge_id, code, caller, "pin_reset")
        if found.member_id != member.id:
            raise NotFoundError(CODE_DONE)
        return await self._save_pin(member, pin)

    async def check_pin(self, member: Member, pin: str) -> Member:
        """The PIN asked at a signature. Five wrong ones stop signing for 30 minutes."""
        if member.kind != "doctor":
            raise PermissionDeniedError(NOT_A_DOCTOR)
        if not member.has_pin:
            raise ConflictError(PIN_NEEDED)
        now = self._now()
        if member.pin_locked(now):
            raise ConflictError(PIN_LOCKED)
        if not pin_matches(pin, member.pin_hash):
            failures = member.pin_failures + 1
            locked = now + PIN_LOCK if failures >= MAX_PIN_FAILURES else None
            await self._store.save_member(
                replace(
                    member,
                    pin_failures=0 if locked else failures,
                    pin_locked_until=locked,
                )
            )
            await self._store.add_activity(Activity(member.tenant_id, member.id, "pin_wrong", now))
            raise KeptRefusal(PIN_LOCKED if locked else PIN_WRONG)
        if member.pin_failures:
            member = replace(member, pin_failures=0, pin_locked_until=None)
            await self._store.save_member(member)
        return member

    async def other_organizations(
        self, session: ProSession, member: Member
    ) -> list[OtherOrganization]:
        """The other organizations where the same doctor (same NPI, same proven phone or
        email) signed in. Empty unless the platform switched the index on."""
        if (
            self._index is None
            or not self._index.enabled
            or member.kind != "doctor"
            or not session.directory_key
        ):
            return []
        return [
            o
            for o in await self._index.find(session.directory_key)
            if o.tenant_id != session.tenant_id
        ]

    @property
    def index_enabled(self) -> bool:
        return self._index is not None and self._index.enabled


class ProPortal:
    """What a signed-in professional sees and does. Every call acts for the member of the
    session, never for one the page names."""

    def __init__(
        self,
        store: ProStore,
        records: ProRecords,
        needs_you: ProNeedsYou | None,
        sign_in: ProSignIn,
        *,
        actor: Callable[[UUID], UUID],
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        """`actor` names, for the records of other modules, the professional who acted."""
        self._store = store
        self._records = records
        self._needs_you = needs_you
        self._sign_in = sign_in
        self._actor = actor
        self._now = now
        self._new_id = new_id

    async def _did(self, member: Member, action: str, record_type: str, record_id: UUID) -> None:
        await self._store.add_activity(
            Activity(member.tenant_id, member.id, action, self._now(), record_type, record_id)
        )

    async def who(self, member: Member) -> tuple[str, str]:
        """The member's organization of the directory: the doctor's name, or the place."""
        if member.kind == "doctor":
            doctor = await self._records.doctor(member.tenant_id, member.directory_id)
            return (doctor.name if doctor else member.name), (doctor.npi if doctor else "")
        place = await self._records.place(member.tenant_id, member.directory_id)
        return (place.name if place else ""), ""

    # ---- doctor ------------------------------------------------------------------------

    def _doctor(self, member: Member) -> None:
        if member.kind != "doctor":
            raise PermissionDeniedError(NOT_A_DOCTOR)

    async def _npi(self, member: Member) -> str:
        doctor = await self._records.doctor(member.tenant_id, member.directory_id)
        return (doctor.npi if doctor else "") or member.npi

    async def home(self, member: Member) -> ProHome:
        tenant_id = member.tenant_id
        if member.kind == "doctor":
            _, to_sign = await self._store.sign_requests(
                tenant_id, doctor_id=member.directory_id, statuses=("waiting",), limit=1
            )
            signed, _ = await self._store.sign_requests(
                tenant_id, doctor_id=member.directory_id, statuses=("signed",), limit=500
            )
            since = self._now() - RECENT
            orders = await self._doctor_orders(member)
            return ProHome(
                to_sign=to_sign,
                signed_recently=sum(1 for s in signed if s.decided_at and s.decided_at >= since),
                open_orders=sum(1 for o in orders if o.status not in CLOSED_ORDER),
                patients=len({o.contact_id for o in orders}),
            )
        shared = await self.shared_orders(member)
        documents = await self.facility_documents(member)
        return ProHome(shared_orders=len(shared), documents=len(documents))

    async def to_sign(self, member: Member, *, status: SignStatus = "waiting") -> list[SignItem]:
        self._doctor(member)
        found, _ = await self._store.sign_requests(
            member.tenant_id, doctor_id=member.directory_id, statuses=(status,), limit=MAX_PAGE
        )
        items: list[SignItem] = []
        for request in found:
            paper = await self._records.paper(member.tenant_id, request.order_id, request.paper_id)
            items.append(SignItem(request, paper))
        return items

    async def _own_request(self, member: Member, request_id: UUID) -> SignRequest:
        found = await self._store.get_sign_request(member.tenant_id, request_id)
        if found is None or found.doctor_id != member.directory_id:
            raise NotFoundError("that paper is not waiting for your signature")
        return found

    async def draft(self, member: Member, request_id: UUID) -> FileView:
        """The paper to read before signing, or the signed copy."""
        self._doctor(member)
        found = await self._own_request(member, request_id)
        document_id = found.signed_document_id or found.document_id
        got = await self._records.open_document(member.tenant_id, document_id)
        if got is None:
            raise NotFoundError("that paper's file is not there any more; call the office")
        await self._did(member, "opened", RECORD_SIGN, found.id)
        return got

    async def sign(self, member: Member, request_ids: Sequence[UUID], pin: str) -> list[UUID]:
        """Sign the chosen papers with the PIN. Each becomes a signed copy on its order and
        the paper is marked signed, as one signed on paper would be."""
        self._doctor(member)
        if not request_ids:
            raise ValidationError("choose the papers to sign")
        if len(request_ids) > MAX_BATCH:
            raise ValidationError(f"sign at most {MAX_BATCH} papers at once")
        member = await self._sign_in.check_pin(member, pin)
        doctor = await self._records.doctor(member.tenant_id, member.directory_id)
        if doctor is None:
            raise ConflictError("you are not on the office's list of doctors; call the office")
        done: list[UUID] = []
        for request_id in dict.fromkeys(request_ids):
            found = await self._own_request(member, request_id)
            if found.status != "waiting":
                raise ConflictError("one of the papers is not waiting for a signature any more")
            now = self._now()
            signed = await self._records.sign_paper(
                member.tenant_id,
                found,
                signer=doctor.name,
                npi=doctor.npi,
                signed_at=now,
                by=self._actor(member.id),
            )
            await self._store.save_sign_request(
                replace(
                    found,
                    status="signed",
                    decided_at=now,
                    signed_by_member=member.id,
                    signed_document_id=signed.document_id,
                )
            )
            await self._did(member, "signed", RECORD_SIGN, found.id)
            done.append(found.id)
        return done

    async def decline(self, member: Member, request_id: UUID, reason: str) -> SignRequest:
        """The doctor will not sign it, and says why. A person of the office follows up."""
        self._doctor(member)
        found = await self._own_request(member, request_id)
        if found.status != "waiting":
            raise ConflictError("this paper is not waiting for a signature any more")
        cleaned = clean_reason(reason, needed=True, what="the reason the office will read")
        now = self._now()
        declined = replace(found, status="declined", decided_at=now, reason=cleaned)
        if self._needs_you is not None:
            declined = replace(
                declined,
                work_item_id=await self._needs_you.raise_item(
                    member.tenant_id,
                    Raised(
                        kind=NEEDS_YOU_DECLINED,
                        record_type=RECORD_SIGN,
                        record_id=found.id,
                        summary="A doctor declined to sign a paper on the doctor portal",
                        details={"order_id": str(found.order_id), "paper_id": str(found.paper_id)},
                    ),
                ),
            )
        await self._store.save_sign_request(declined)
        await self._did(member, "declined", RECORD_SIGN, found.id)
        return declined

    async def _doctor_orders(self, member: Member) -> list[ProOrder]:
        npi = await self._npi(member)
        if not npi:
            return []
        return await self._records.orders_by_npi(member.tenant_id, npi)

    async def orders(self, member: Member, *, open_only: bool | None = None) -> list[ProOrder]:
        self._doctor(member)
        found = await self._doctor_orders(member)
        if open_only is True:
            return [o for o in found if o.status not in CLOSED_ORDER]
        if open_only is False:
            return [o for o in found if o.status in CLOSED_ORDER]
        return found

    async def patients(self, member: Member, query: str = "") -> list[ProPatient]:
        self._doctor(member)
        wanted = " ".join(query.lower().split())
        seen: dict[UUID, ProPatient] = {}
        for order in await self._doctor_orders(member):
            if order.contact_id in seen:
                continue
            if wanted and wanted not in f"{order.patient_name} {order.patient_dob}".lower():
                continue
            seen[order.contact_id] = ProPatient(
                order.contact_id, order.patient_name, order.patient_dob
            )
        return sorted(seen.values(), key=lambda p: p.name.lower())

    async def patient(
        self, member: Member, contact_id: UUID
    ) -> tuple[ProPatient, list[ProOrder], list[ProPaper], list[ComplianceView]]:
        """One of the doctor's patients: only one on an order the doctor prescribed."""
        self._doctor(member)
        orders = [o for o in await self._doctor_orders(member) if o.contact_id == contact_id]
        if not orders:
            raise NotFoundError("that patient is not on one of your orders")
        found = await self._records.patient(member.tenant_id, contact_id)
        if found is None:
            raise NotFoundError("that patient is not on one of your orders")
        papers: list[ProPaper] = []
        for order in orders:
            papers.extend(await self._records.papers(member.tenant_id, order.id))
        devices = await self._records.compliance(member.tenant_id, [o.id for o in orders])
        await self._did(member, "viewed_patient", "contact", contact_id)
        return found, orders, papers, devices

    async def compliance(self, member: Member) -> list[ComplianceView]:
        self._doctor(member)
        orders = await self._doctor_orders(member)
        return await self._records.compliance(member.tenant_id, [o.id for o in orders])

    async def doctor_documents(self, member: Member) -> list[DocumentView]:
        """The documents the organization chose to show, on the doctor's orders, and the
        papers the doctor signed here."""
        self._doctor(member)
        settings = await self._store.pro_settings(member.tenant_id)
        orders = await self._doctor_orders(member)
        found = (
            await self._records.documents(
                member.tenant_id, [o.id for o in orders], settings.doctor_document_kinds
            )
            if settings.doctor_document_kinds
            else []
        )
        signed, _ = await self._store.sign_requests(
            member.tenant_id, doctor_id=member.directory_id, statuses=("signed",), limit=MAX_PAGE
        )
        signed_ids = {s.signed_document_id for s in signed if s.signed_document_id}
        known = {d.id for d in found}
        if signed_ids - known:
            orders_signed = list({s.order_id for s in signed})
            for document in await self._records.documents(member.tenant_id, orders_signed, ()):
                if document.id in signed_ids and document.id not in known:
                    found.append(document)
        return sorted(found, key=lambda d: d.received_at, reverse=True)

    async def profile(self, member: Member) -> tuple[DoctorView | None, list[ProfileRequest]]:
        """The doctor as the office has them, and what they asked to change."""
        self._doctor(member)
        requests, _ = await self._store.profile_requests(
            member.tenant_id, member_id=member.id, status=None, limit=20, offset=0
        )
        return await self._records.doctor(member.tenant_id, member.directory_id), requests

    async def ask_profile(self, member: Member, values: Mapping[str, str]) -> ProfileRequest:
        self._doctor(member)
        cleaned = clean_profile(dict(values))
        _, pending = await self._store.profile_requests(
            member.tenant_id, member_id=member.id, status="pending", limit=1, offset=0
        )
        if pending >= 3:
            raise ConflictError("the office has your earlier requests to look at first")
        request = ProfileRequest(
            id=self._new_id(),
            tenant_id=member.tenant_id,
            member_id=member.id,
            doctor_id=member.directory_id,
            values=cleaned,
            status="pending",
            created_at=self._now(),
        )
        if self._needs_you is not None:
            request = replace(
                request,
                work_item_id=await self._needs_you.raise_item(
                    member.tenant_id,
                    Raised(
                        kind=NEEDS_YOU_PROFILE,
                        record_type=RECORD_PROFILE,
                        record_id=request.id,
                        summary="A doctor asked to change their details on the doctor portal",
                        details={"doctor_id": str(member.directory_id)},
                    ),
                ),
            )
        await self._store.add_profile_request(request)
        return request

    # ---- facility or lab ---------------------------------------------------------------

    def _facility(self, member: Member) -> None:
        if member.kind != "facility":
            raise PermissionDeniedError("only a facility or lab sees shared orders")

    async def shared_orders(self, member: Member) -> list[tuple[Share, ProOrder]]:
        self._facility(member)
        shares, _ = await self._store.shares(
            member.tenant_id, place_id=member.directory_id, live_only=True, limit=MAX_PAGE
        )
        found: list[tuple[Share, ProOrder]] = []
        for share in shares:
            order = await self._records.order(member.tenant_id, share.order_id)
            if order is not None:
                found.append((share, order))
        return found

    async def _shared(self, member: Member, order_id: UUID) -> Share:
        self._facility(member)
        shares, _ = await self._store.shares(
            member.tenant_id, place_id=member.directory_id, order_id=order_id, live_only=True
        )
        if not shares:
            raise NotFoundError("that order is not shared with you")
        return shares[0]

    async def facility_documents(
        self, member: Member, order_id: UUID | None = None
    ) -> list[DocumentView]:
        self._facility(member)
        settings = await self._store.pro_settings(member.tenant_id)
        if order_id is not None:
            await self._shared(member, order_id)
            order_ids = [order_id]
        else:
            order_ids = [o.id for _, o in await self.shared_orders(member)]
        if not settings.facility_document_kinds:
            return []
        return await self._records.documents(
            member.tenant_id, order_ids, settings.facility_document_kinds
        )

    async def download(self, member: Member, document_id: UUID) -> FileView:
        """A document the member may see: on a doctor's order of a chosen kind or signed
        here; on a facility's shared order of a chosen kind."""
        allowed = (
            await self.doctor_documents(member)
            if member.kind == "doctor"
            else await self.facility_documents(member)
        )
        if document_id not in {d.id for d in allowed}:
            raise NotFoundError("that document is not one you can see")
        got = await self._records.open_document(member.tenant_id, document_id)
        if got is None:
            raise NotFoundError("that document is not one you can see")
        await self._did(member, "downloaded", "document", document_id)
        return got

    async def download_all(self, member: Member, order_id: UUID) -> bytes:
        """Every document of a shared order the member may see, in one zip file."""
        documents = await self.facility_documents(member, order_id)
        if not documents:
            raise NotFoundError("there are no documents to download on this order")
        buffer = io.BytesIO()
        names: set[str] = set()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for document in documents:
                got = await self._records.open_document(member.tenant_id, document.id)
                if got is None:
                    continue
                base = "".join(c for c in got.title if c.isalnum() or c in " -_.")[:80]
                name = base or "document"
                count = 1
                while name in names:
                    count += 1
                    name = f"{base} ({count})"
                names.add(name)
                archive.writestr(name + _extension(got.content_type), got.data)
        await self._did(member, "downloaded_all", "order", order_id)
        return buffer.getvalue()

    async def send_result(
        self,
        member: Member,
        order_id: UUID,
        *,
        title: str,
        data: bytes,
        content_type: str,
    ) -> UUID:
        """A facility or lab sends a result back on a shared order. It is filed on the
        order as the kind the organization chose, and a person is told."""
        share = await self._shared(member, order_id)
        settings = await self._store.pro_settings(member.tenant_id)
        if not settings.result_kind:
            raise ConflictError("sending results here is not switched on; call the office")
        if content_type not in ALLOWED_RESULT_TYPES:
            raise ValidationError("send a PDF or a picture (PNG, JPEG or TIFF)")
        if not data or len(data) > MAX_UPLOAD:
            raise ValidationError("the file is empty or larger than 20 MB")
        cleaned = " ".join(title.split())[:120] or "Result"
        document_id = await self._records.add_result(
            member.tenant_id,
            order_id,
            kind=settings.result_kind,
            title=cleaned,
            data=data,
            content_type=content_type,
            by=self._actor(member.id),
        )
        if self._needs_you is not None:
            await self._needs_you.raise_item(
                member.tenant_id,
                Raised(
                    kind=NEEDS_YOU_RESULT,
                    record_type=RECORD_SHARE,
                    record_id=share.id,
                    summary="A facility or lab sent a result on the portal",
                    details={"order_id": str(order_id), "document_id": str(document_id)},
                ),
            )
        await self._did(member, "sent_result", "document", document_id)
        return document_id


def _extension(content_type: str) -> str:
    return {
        "application/pdf": ".pdf",
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/tiff": ".tif",
    }.get(content_type, "")


class ProStaff:
    """The professionals' portal as the organization's people work it."""

    def __init__(
        self,
        store: ProStore,
        links: SecureLinkService,
        records: ProRecords,
        sender: ProSender | None,
        needs_you: ProNeedsYou | None,
        *,
        portal_url: Callable[[UUID], str],
        index_enabled: bool = False,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
        recipients: ShareRecipients | None = None,
    ) -> None:
        self._store = store
        self._links = links
        self._records = records
        self._sender = sender
        self._needs_you = needs_you
        # The recipient check before patient data leaves (off until switched on). None:
        # not asked, as before.
        self._recipients = recipients
        self._portal_url = portal_url
        self.index_enabled = index_enabled
        self._now = now
        self._new_id = new_id

    async def _view(self, member: Member) -> MemberView:
        if member.kind == "doctor":
            doctor = await self._records.doctor(member.tenant_id, member.directory_id)
            name = doctor.name if doctor else ""
        else:
            place = await self._records.place(member.tenant_id, member.directory_id)
            name = place.name if place else ""
        return MemberView(member, name, bool(member.mobile), bool(member.email))

    async def members(
        self,
        tenant_id: UUID,
        *,
        kind: str | None,
        directory_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[list[MemberView], int]:
        found, total = await self._store.members(
            tenant_id,
            kind=_kind(kind) if kind else None,
            directory_id=directory_id,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )
        return [await self._view(m) for m in found], total

    async def member(self, tenant_id: UUID, member_id: UUID) -> MemberView:
        found = await self._store.get_member(tenant_id, member_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that member is not in your records")
        return await self._view(found)

    async def _addresses(self, email: str, mobile: str) -> tuple[str, str]:
        cleaned_email = address_of("email", email)[1] if email.strip() else ""
        cleaned_mobile = address_of("text", mobile)[1] if mobile.strip() else ""
        if not cleaned_email and not cleaned_mobile:
            raise ValidationError("give a mobile phone or an email for the code")
        return cleaned_email, cleaned_mobile

    async def _taken(
        self, tenant_id: UUID, email: str, mobile: str, member_id: UUID | None
    ) -> None:
        for kind, value in (("email", email), ("text", mobile)):
            if not value:
                continue
            lookup = await self._store.fingerprint(tenant_id, kind, value)
            for other in await self._store.members_by_address(tenant_id, kind, lookup):
                if other.id != member_id:
                    raise ConflictError(
                        f"another member, {other.name}, signs in with that "
                        f"{'mobile phone' if kind == 'text' else 'email'}"
                    )

    async def add(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        kind: str,
        directory_id: UUID,
        name: str,
        email: str,
        mobile: str,
    ) -> MemberView:
        chosen = _kind(kind)
        npi = ""
        if chosen == "doctor":
            doctor = await self._records.doctor(tenant_id, directory_id)
            if doctor is None or not doctor.active:
                raise NotFoundError("that doctor is not in your directory")
            npi = doctor.npi
            name = name or doctor.name
        else:
            place = await self._records.place(tenant_id, directory_id)
            if place is None or not place.active:
                raise NotFoundError("that facility or lab is not in your directory")
        cleaned_email, cleaned_mobile = await self._addresses(email, mobile)
        await self._taken(tenant_id, cleaned_email, cleaned_mobile, None)
        now = self._now()
        member = Member(
            id=self._new_id(),
            tenant_id=tenant_id,
            kind=chosen,
            directory_id=directory_id,
            name=clean_name(name),
            created_at=now,
            updated_at=now,
            email=cleaned_email,
            mobile=cleaned_mobile,
            npi=npi,
            created_by=by,
            updated_by=by,
        )
        await self._store.add_member(member)
        return await self._view(member)

    async def change(
        self,
        tenant_id: UUID,
        by: UUID,
        member_id: UUID,
        *,
        name: str,
        email: str,
        mobile: str,
        enabled: bool,
    ) -> MemberView:
        found = (await self.member(tenant_id, member_id)).member
        cleaned_email, cleaned_mobile = await self._addresses(email, mobile)
        await self._taken(tenant_id, cleaned_email, cleaned_mobile, member_id)
        npi = found.npi
        if found.kind == "doctor":
            doctor = await self._records.doctor(tenant_id, found.directory_id)
            npi = doctor.npi if doctor else npi
        changed = replace(
            found,
            name=clean_name(name),
            email=cleaned_email,
            mobile=cleaned_mobile,
            enabled=enabled,
            npi=npi,
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_member(changed)
        return await self._view(changed)

    async def clear_pin(self, tenant_id: UUID, by: UUID, member_id: UUID) -> MemberView:
        """A person clears a doctor's PIN: the doctor chooses a new one at the next
        signature."""
        found = (await self.member(tenant_id, member_id)).member
        changed = replace(
            found,
            pin_hash="",
            pin_set_at=None,
            pin_failures=0,
            pin_locked_until=None,
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_member(changed)
        return await self._view(changed)

    async def invite(
        self, tenant_id: UUID, by: UUID, member_id: UUID, *, channel: str, days: int | None
    ) -> None:
        found = (await self.member(tenant_id, member_id)).member
        if not found.enabled:
            raise ConflictError("switch the member on first")
        address = found.mobile if channel == "text" else found.email
        if channel not in ("text", "email"):
            raise ValidationError("send it by text or email")
        if not address:
            raise ValidationError(
                f"there is no {'mobile phone' if channel == 'text' else 'email'} for the member"
            )
        if self._sender is None:
            raise ConflictError("messaging is not connected yet")
        issued = await self._links.issue(
            tenant_id,
            purpose=PRO_INVITE,
            contact_id=found.id,
            record_type=INVITE_RECORD,
            record_id=found.id,
            days=days,
            single_use=True,
            by=by,
            by_module="portal",
        )
        url = f"{self._portal_url(tenant_id)}/invite#t={issued.token}"
        sent = await self._sender.send_invite(
            tenant_id, found.id, channel, address, url, issued.link.id, by, clean_days(days)
        )
        if not sent:
            raise ConflictError("the invitation could not be sent; see the messages for why")

    async def activity(self, tenant_id: UUID, member_id: UUID) -> list[Activity]:
        await self.member(tenant_id, member_id)
        return await self._store.activity(tenant_id, member_id, 100)

    # ---- papers for a doctor's signature ------------------------------------------------

    async def order_papers(
        self, tenant_id: UUID, order_number: str
    ) -> tuple[ProOrder, list[ProPaper], list[DocumentView], list[SignRequest]]:
        """An order by its number, with its papers, its documents and what was sent."""
        order = await self._records.order_number(tenant_id, order_number.strip())
        if order is None:
            raise NotFoundError("there is no order with that number")
        papers = await self._records.papers(tenant_id, order.id)
        documents = await self._records.order_documents_all(tenant_id, order.id)
        sent, _ = await self._store.sign_requests(tenant_id, order_id=order.id, limit=MAX_PAGE)
        return order, papers, documents, sent

    async def send_for_signature(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        order_id: UUID,
        paper_id: UUID,
        doctor_id: UUID,
        document_id: UUID,
        note: str,
    ) -> SignRequest:
        """Put a paper on a doctor's portal to sign. The paper is recorded as asked of the
        doctor through the portal; the doctor must have a member who may sign in."""
        paper = await self._records.paper(tenant_id, order_id, paper_id)
        if paper is None:
            raise NotFoundError("that paper is not on the order")
        if paper.state not in ("needed", "requested"):
            raise ConflictError("only a paper still needed or asked for is sent to sign")
        doctors, _ = await self._store.members(
            tenant_id, kind="doctor", directory_id=doctor_id, limit=5, offset=0
        )
        if not any(m.enabled for m in doctors):
            raise ConflictError("add the doctor to the doctor portal first")
        documents = {d.id for d in await self._records.order_documents_all(tenant_id, order_id)}
        if document_id not in documents:
            raise ValidationError("choose a document of this order for the doctor to sign")
        waiting, _ = await self._store.sign_requests(
            tenant_id, order_id=order_id, statuses=("waiting",), limit=MAX_PAGE
        )
        if any(w.paper_id == paper_id for w in waiting):
            raise ConflictError("this paper is waiting for a doctor's signature already")
        cleaned = " ".join(note.split())
        if len(cleaned) > MAX_NOTE:
            raise ValidationError(f"keep the note under {MAX_NOTE} characters")
        await self._records.ask_paper(tenant_id, by, order_id, paper_id, doctor_id)
        request = SignRequest(
            id=self._new_id(),
            tenant_id=tenant_id,
            doctor_id=doctor_id,
            order_id=order_id,
            paper_id=paper_id,
            document_id=document_id,
            status="waiting",
            sent_at=self._now(),
            sent_by=by,
            note=cleaned,
        )
        await self._store.add_sign_request(request)
        return request

    async def sign_requests(
        self,
        tenant_id: UUID,
        *,
        status: SignStatus | None,
        doctor_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[list[SignItem], int]:
        found, total = await self._store.sign_requests(
            tenant_id,
            doctor_id=doctor_id,
            statuses=(status,) if status else (),
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )
        items = [
            SignItem(r, await self._records.paper(tenant_id, r.order_id, r.paper_id)) for r in found
        ]
        return items, total

    async def withdraw_signature(
        self, tenant_id: UUID, by: UUID, request_id: UUID, reason: str
    ) -> SignRequest:
        found = await self._store.get_sign_request(tenant_id, request_id)
        if found is None:
            raise NotFoundError("that request is not in your records")
        if found.status not in ("waiting", "declined"):
            raise ConflictError("only a paper waiting or declined is withdrawn")
        done = replace(
            found,
            status="withdrawn",
            decided_at=found.decided_at or self._now(),
            reason=clean_reason(reason, needed=True) if found.status == "waiting" else found.reason,
        )
        await self._store.save_sign_request(done)
        if self._needs_you is not None and found.work_item_id is not None:
            await self._needs_you.settle(tenant_id, found.work_item_id, by, "Withdrawn")
        return done

    # ---- orders shared with a facility or lab ------------------------------------------

    async def share(
        self, tenant_id: UUID, by: UUID, *, order_id: UUID, place_id: UUID, note: str
    ) -> Share:
        place = await self._records.place(tenant_id, place_id)
        if place is None or not place.active:
            raise NotFoundError("that facility or lab is not in your directory")
        if await self._records.order(tenant_id, order_id) is None:
            raise NotFoundError("that order is not in your records")
        live, _ = await self._store.shares(tenant_id, place_id=place_id, order_id=order_id)
        if live:
            return live[0]
        cleaned = " ".join(note.split())
        if len(cleaned) > MAX_NOTE:
            raise ValidationError(f"keep the note under {MAX_NOTE} characters")
        share = Share(
            id=self._new_id(),
            tenant_id=tenant_id,
            place_id=place_id,
            order_id=order_id,
            shared_at=self._now(),
            shared_by=by,
            note=cleaned,
        )
        if self._recipients is not None:
            why = await self._recipients.waits(tenant_id, place_id=place_id, order_id=order_id)
            if why:
                # Not shared: a "Needs you" item asks a person to confirm the place first.
                return replace(share, held=why[:500])
        await self._store.add_share(share)
        return share

    async def shares(
        self,
        tenant_id: UUID,
        *,
        place_id: UUID | None,
        order_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[list[tuple[Share, ProOrder | None, str]], int]:
        found, total = await self._store.shares(
            tenant_id,
            place_id=place_id,
            order_id=order_id,
            live_only=True,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )
        rows: list[tuple[Share, ProOrder | None, str]] = []
        for share in found:
            place = await self._records.place(tenant_id, share.place_id)
            rows.append(
                (
                    share,
                    await self._records.order(tenant_id, share.order_id),
                    place.name if place else "",
                )
            )
        return rows, total

    async def unshare(self, tenant_id: UUID, by: UUID, share_id: UUID) -> Share:
        found = await self._store.get_share(tenant_id, share_id)
        if found is None:
            raise NotFoundError("that share is not in your records")
        if not found.live:
            return found
        done = replace(found, withdrawn_at=self._now(), withdrawn_by=by)
        await self._store.save_share(done)
        return done

    # ---- a doctor's asked-for changes ----------------------------------------------------

    async def profile_requests(
        self,
        tenant_id: UUID,
        *,
        status: ProRequestStatus | None,
        limit: int,
        offset: int,
    ) -> tuple[list[ProfileRequest], int]:
        return await self._store.profile_requests(
            tenant_id,
            member_id=None,
            status=status,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def decide_profile(
        self, tenant_id: UUID, by: UUID, request_id: UUID, *, approve: bool, reason: str
    ) -> ProfileRequest:
        found = await self._store.get_profile_request(tenant_id, request_id)
        if found is None:
            raise NotFoundError("that request is not in your records")
        check_decided(found.status)
        cleaned = clean_reason(reason, needed=not approve, what="why it is declined")
        if approve:
            await self._records.apply_profile(tenant_id, by, found.doctor_id, found.values)
        done = replace(
            found,
            status="approved" if approve else "declined",
            decided_at=self._now(),
            decided_by=by,
            reason=cleaned,
        )
        await self._store.save_profile_request(done)
        if self._needs_you is not None and found.work_item_id is not None:
            await self._needs_you.settle(
                tenant_id, found.work_item_id, by, "Approved" if approve else f"Declined: {cleaned}"
            )
        return done

    # ---- settings ----------------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> ProSettings:
        return await self._store.pro_settings(tenant_id)

    async def save_settings(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        doctor_document_kinds: Sequence[str],
        facility_document_kinds: Sequence[str],
        result_kind: str,
    ) -> ProSettings:
        known = [code for code, _ in await self._records.document_kinds(tenant_id)]
        result = result_kind.strip()
        if result and result not in known:
            raise ValidationError(f"{result} is not on your document type list")
        saved = ProSettings(
            tenant_id=tenant_id,
            doctor_document_kinds=clean_kinds(doctor_document_kinds, known),
            facility_document_kinds=clean_kinds(facility_document_kinds, known),
            result_kind=result,
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_pro_settings(saved)
        return saved
