"""The referral portal's use cases: a referral source signing in with a code, finding a
location, registering a patient with documents and seeing what they sent; the client's
staff inviting and switching off referral sources, listing locations and switching the
portal on; and Intake's pass handing each registration to Intake as one referral packet.

See `domain/referral_portal.py` for what the portal is and is not.
"""

from __future__ import annotations

import asyncio
import builtins
import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol
from uuid import UUID, uuid4

import structlog

from connect.integrations.ports import (
    Captcha,
    DocumentReadError,
    EditedDocument,
    OutsideSystemError,
)
from connect.modules.intake.application.engine import Checkpoint, isolated
from connect.modules.intake.application.ports import Files
from connect.modules.intake.domain.branch_choice import BranchOffice
from connect.modules.intake.domain.case import Case, Fax, FaxSource
from connect.modules.intake.domain.referral_portal import (
    CAPTCHA,
    CODE_DONE,
    CODE_LIFE,
    CONFIRM_PATIENT,
    DAY,
    MAX_FILES,
    MAX_PER_DAY,
    MAX_TOTAL_BYTES,
    PORTAL_OFF,
    REFERRAL_MARK,
    RESEND_AFTER,
    SENT,
    SESSION_ENDED,
    SESSION_LONGEST,
    SUBMISSION_MARK,
    WRONG_CODE,
    CaseState,
    Challenge,
    Counts,
    FileKind,
    FoundLocation,
    ListedLocation,
    Outcome,
    PatientEntry,
    PortalSettings,
    Progress,
    ReferralUser,
    Session,
    Sheet,
    Submission,
    SubmissionFile,
    SubmissionStatus,
    check_decline,
    check_file,
    clean_email,
    clean_location,
    clean_patient,
    clean_user,
    code_hash,
    find_locations,
    lock_reason,
    masked,
    new_code,
    new_token,
    number_for,
    progress_of,
    send_refusal,
    sheet_for,
    sheet_text,
    token_hash,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    UnauthorizedError,
    ValidationError,
)
from connect.platform.common.time import utcnow

log = structlog.get_logger(__name__)

REFERRAL_SENDER = "Referral portal"
PASS_LIMIT = 20
"""Registrations handed to Intake in one pass."""


# ---- ports ------------------------------------------------------------------------------


class ReferralStore(Protocol):
    async def fingerprint(self, tenant_id: UUID, kind: str, value: str) -> bytes: ...

    async def counts(
        self, tenant_id: UUID, address: bytes, caller: bytes, now: datetime
    ) -> Counts: ...

    async def add_event(
        self,
        tenant_id: UUID,
        *,
        address: bytes | None,
        caller: bytes,
        outcome: Outcome,
        at: datetime,
    ) -> None: ...

    async def add_challenge(self, challenge: Challenge) -> None: ...

    async def get_challenge(self, tenant_id: UUID, challenge_id: UUID) -> Challenge | None:
        """Locked for the rest of the transaction."""
        ...

    async def save_challenge(self, challenge: Challenge) -> None: ...

    async def add_session(self, session: Session) -> None: ...

    async def session_by_token(self, tenant_id: UUID, token_hash: bytes) -> Session | None: ...

    async def save_session(self, session: Session) -> None: ...

    async def settings(self, tenant_id: UUID) -> PortalSettings: ...

    async def save_settings(self, settings: PortalSettings) -> None: ...

    async def locations(self, tenant_id: UUID) -> dict[UUID, ListedLocation]: ...

    async def save_location(self, location: ListedLocation) -> None: ...

    async def user(self, tenant_id: UUID, user_id: UUID) -> ReferralUser | None: ...

    async def user_by_email(self, tenant_id: UUID, email: str) -> ReferralUser | None: ...

    async def users(
        self, tenant_id: UUID, *, place_id: UUID | None = None
    ) -> builtins.list[ReferralUser]: ...

    async def add_user(self, user: ReferralUser) -> None: ...

    async def save_user(self, user: ReferralUser) -> None: ...

    async def add_submission(self, submission: Submission) -> None: ...

    async def get_submission(self, tenant_id: UUID, submission_id: UUID) -> Submission | None:
        """Locked for the rest of the transaction."""
        ...

    async def save_submission(self, submission: Submission) -> None: ...

    async def submissions(
        self,
        tenant_id: UUID,
        *,
        user_id: UUID | None = None,
        place_id: UUID | None = None,
        status: SubmissionStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Submission], int]: ...

    async def waiting(self, tenant_id: UUID, limit: int) -> builtins.list[Submission]:
        """Registrations not yet in Intake, oldest first, locked and skipped by a second
        pass running at the same time."""
        ...

    async def sent_since(self, tenant_id: UUID, user_id: UUID, since: datetime) -> int: ...

    async def case_states(
        self, tenant_id: UUID, case_ids: Sequence[UUID]
    ) -> dict[UUID, CaseState]: ...


@dataclass(frozen=True, slots=True)
class FacilityView:
    id: UUID
    name: str
    active: bool = True
    city: str = ""
    state: str = ""


class Facilities(Protocol):
    """The client's directory facilities (hospitals, clinics, nursing homes)."""

    async def facility(self, tenant_id: UUID, place_id: UUID) -> FacilityView | None: ...

    async def facilities(
        self, tenant_id: UUID, place_ids: Sequence[UUID]
    ) -> dict[UUID, FacilityView]: ...

    async def search(self, tenant_id: UUID, text: str, limit: int) -> list[FacilityView]:
        """Active facilities whose name fits the words, for inviting a referral source."""
        ...


class Branches(Protocol):
    async def offices(self, tenant_id: UUID) -> builtins.list[BranchOffice]: ...


@dataclass(frozen=True, slots=True)
class OrganizationView:
    name: str
    phone: str = ""


class Organizations(Protocol):
    async def organization(self, tenant_id: UUID) -> OrganizationView: ...


class ReferralMail(Protocol):
    async def send_code(self, tenant_id: UUID, email: str, code: str, organization: str) -> bool:
        """The one-time code. False when it could not go."""
        ...

    async def send_invite(
        self, tenant_id: UUID, user: ReferralUser, organization: str, url: str
    ) -> bool:
        """The invitation. False when it could not go."""
        ...


class SheetPrinter(Protocol):
    def png(self, sheet: Sheet) -> bytes:
        """The first page of a referral packet as a letter-size PNG."""
        ...


class PageJoiner(Protocol):
    """The part of the page tools (`PageEditor`) the packet needs."""

    def append(
        self, data: bytes, content_type: str, *, other: bytes, other_type: str
    ) -> EditedDocument: ...


class IntakeIn(Protocol):
    """What the handover needs of Intake's engine."""

    async def receive(
        self,
        tenant_id: UUID,
        *,
        data: bytes,
        content_type: str,
        source: FaxSource,
        sender: str,
        subject: str = "",
        cover_note: str = "",
    ) -> Fax: ...

    async def sort(self, tenant_id: UUID, fax_id: UUID) -> builtins.list[Case]: ...

    async def advance(
        self, tenant_id: UUID, case_id: UUID, *, checkpoint: Checkpoint | None = None
    ) -> Case: ...


class CaseMarks(Protocol):
    async def get_case(self, tenant_id: UUID, case_id: UUID) -> Case | None: ...

    async def save_case(self, case: Case) -> None: ...


# ---- signing in -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Started:
    challenge_id: UUID
    sent_to: str
    resend_after_seconds: int
    message: str
    local_code: str = ""


@dataclass(frozen=True, slots=True)
class SignedIn:
    token: str
    session: Session
    user: ReferralUser


class ReferralSignIn:
    def __init__(
        self,
        store: ReferralStore,
        mail: ReferralMail | None,
        organizations: Organizations,
        *,
        captcha: Captcha | None = None,
        show_codes: bool = False,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        """`show_codes` is for a developer's machine, where nothing is really sent."""
        self._store = store
        self._mail = mail
        self._organizations = organizations
        self._captcha = captcha
        self._show_codes = show_codes
        self._now = now
        self._new_id = new_id

    @property
    def captcha_name(self) -> str:
        return self._captcha.name if self._captcha is not None else ""

    @property
    def captcha_key(self) -> str:
        return self._captcha.site_key if self._captcha is not None else ""

    async def _open(self, tenant_id: UUID) -> None:
        if not (await self._store.settings(tenant_id)).enabled:
            raise ConflictError(PORTAL_OFF)

    async def _human(self, tenant_id: UUID, token: str, caller: str, caller_print: bytes) -> None:
        captcha = self._captcha
        if captcha is None:
            return
        try:
            good = await asyncio.to_thread(lambda: captcha.verify(token=token, caller=caller))
        except OutsideSystemError:
            log.warning("referral_portal.captcha_unavailable", tenant_id=str(tenant_id))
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

    async def _send(self, tenant_id: UUID, email: str, code: str) -> bool:
        if self._mail is None:
            return False
        organization = (await self._organizations.organization(tenant_id)).name
        return await self._mail.send_code(tenant_id, email, code, organization)

    async def start(self, tenant_id: UUID, *, email: str, captcha: str, caller: str) -> Started:
        """Send a code when the email is a referral source who may sign in. The answer is
        the same when it is not."""
        await self._open(tenant_id)
        wanted = clean_email(email)
        now = self._now()
        caller_print = await self._store.fingerprint(tenant_id, "caller", caller)
        await self._human(tenant_id, captcha, caller, caller_print)
        lookup = await self._store.fingerprint(tenant_id, "email", wanted)
        refused = send_refusal(await self._store.counts(tenant_id, lookup, caller_print, now), now)
        if refused:
            raise ConflictError(refused)
        user = await self._store.user_by_email(tenant_id, wanted)
        allowed = user if user is not None and user.may_sign_in else None
        challenge_id = self._new_id()
        code = new_code()
        await self._store.add_challenge(
            Challenge(
                id=challenge_id,
                tenant_id=tenant_id,
                address_lookup=lookup,
                code_hash=code_hash(challenge_id, code),
                created_at=now,
                expires_at=now + CODE_LIFE,
                sent_at=now,
                user_id=allowed.id if allowed is not None else None,
            )
        )
        sent = allowed is not None and await self._send(tenant_id, wanted, code)
        await self._store.add_event(
            tenant_id,
            address=lookup,
            caller=caller_print,
            outcome="sent" if sent else "no_match",
            at=now,
        )
        return Started(
            challenge_id=challenge_id,
            sent_to=masked(wanted),
            resend_after_seconds=int(RESEND_AFTER.total_seconds()),
            message=SENT,
            local_code=code if sent and self._show_codes else "",
        )

    async def resend(
        self, tenant_id: UUID, challenge_id: UUID, *, email: str, caller: str
    ) -> Started:
        """A new code for the same email, after a minute."""
        await self._open(tenant_id)
        found = await self._store.get_challenge(tenant_id, challenge_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError(CODE_DONE)
        now = self._now()
        if found.used_at is not None or now - found.created_at > CODE_LIFE * 3:
            raise ConflictError(CODE_DONE)
        if now - found.sent_at < RESEND_AFTER:
            raise ConflictError("Please wait a minute before asking for a new code.")
        wanted = clean_email(email)
        lookup = await self._store.fingerprint(tenant_id, "email", wanted)
        if lookup != found.address_lookup:
            raise ValidationError("give the same email as before")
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
        user = await self._store.user(tenant_id, found.user_id) if found.user_id else None
        sent = user is not None and user.may_sign_in and await self._send(tenant_id, wanted, code)
        await self._store.add_event(
            tenant_id,
            address=lookup,
            caller=caller_print,
            outcome="sent" if sent else "no_match",
            at=now,
        )
        return Started(
            challenge_id=found.id,
            sent_to=masked(wanted),
            resend_after_seconds=int(RESEND_AFTER.total_seconds()),
            message=SENT,
            local_code=code if sent and self._show_codes else "",
        )

    async def verify(
        self, tenant_id: UUID, challenge_id: UUID, *, code: str, caller: str
    ) -> SignedIn:
        """A right code begins a session. A wrong one counts against the email."""
        await self._open(tenant_id)
        found = await self._store.get_challenge(tenant_id, challenge_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError(CODE_DONE)
        now = self._now()
        caller_print = await self._store.fingerprint(tenant_id, "caller", caller)
        locked = lock_reason(
            await self._store.counts(tenant_id, found.address_lookup, caller_print, now), now
        )
        if locked:
            raise ConflictError(locked)
        if not found.usable(now):
            raise ConflictError(CODE_DONE)
        user = await self._store.user(tenant_id, found.user_id) if found.user_id else None
        right = (
            user is not None and user.may_sign_in and code_hash(found.id, code) == found.code_hash
        )
        if not right or user is None:
            await self._store.save_challenge(replace(found, tries=found.tries + 1))
            await self._store.add_event(
                tenant_id,
                address=found.address_lookup,
                caller=caller_print,
                outcome="wrong_code",
                at=now,
            )
            raise ValidationError(WRONG_CODE)
        await self._store.save_challenge(replace(found, used_at=now))
        signed = replace(user, status="active", last_sign_in_at=now)
        await self._store.save_user(signed)
        token = new_token()
        session = Session(
            id=self._new_id(),
            tenant_id=tenant_id,
            user_id=user.id,
            token_hash=token_hash(token),
            created_at=now,
            last_seen_at=now,
            expires_at=now + SESSION_LONGEST,
        )
        await self._store.add_session(session)
        await self._store.add_event(
            tenant_id,
            address=found.address_lookup,
            caller=caller_print,
            outcome="signed_in",
            at=now,
        )
        return SignedIn(token, session, signed)

    async def session(self, tenant_id: UUID, token: str) -> tuple[Session, ReferralUser]:
        """The live session this token is, and who it is, kept alive by its use. A switched
        off referral source or a portal switched off ends it: 401."""
        if not token:
            raise UnauthorizedError(SESSION_ENDED)
        found = await self._store.session_by_token(tenant_id, token_hash(token))
        now = self._now()
        if found is None or found.tenant_id != tenant_id or not found.alive(now):
            raise UnauthorizedError(SESSION_ENDED)
        user = await self._store.user(tenant_id, found.user_id)
        settings = await self._store.settings(tenant_id)
        if user is None or not user.may_sign_in or not settings.enabled:
            await self._store.save_session(replace(found, ended_at=now))
            raise UnauthorizedError(SESSION_ENDED)
        touched = replace(found, last_seen_at=now)
        await self._store.save_session(touched)
        return touched, user

    async def end(self, tenant_id: UUID, token: str) -> None:
        if not token:
            return
        found = await self._store.session_by_token(tenant_id, token_hash(token))
        if found is not None and found.ended_at is None:
            await self._store.save_session(replace(found, ended_at=self._now()))


# ---- the referral source's own pages ------------------------------------------------------


@dataclass(frozen=True, slots=True)
class UploadedFile:
    name: str
    kind: FileKind
    content_type: str
    data: bytes


@dataclass(frozen=True, slots=True)
class SubmissionView:
    submission: Submission
    progress: Progress
    facility: str = ""
    location: str = ""
    sent_by: str = ""


class ReferralDesk:
    """What a signed-in referral source does. Every call names the referral source; a
    registration of someone else is answered as not found."""

    def __init__(
        self,
        store: ReferralStore,
        files: Files,
        branches: Branches,
        facilities: Facilities,
        organizations: Organizations,
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._files = files
        self._branches = branches
        self._facilities = facilities
        self._organizations = organizations
        self._now = now
        self._new_id = new_id

    async def organization(self, tenant_id: UUID) -> OrganizationView:
        return await self._organizations.organization(tenant_id)

    async def settings(self, tenant_id: UUID) -> PortalSettings:
        return await self._store.settings(tenant_id)

    async def facility_name(self, tenant_id: UUID, place_id: UUID) -> str:
        found = await self._facilities.facility(tenant_id, place_id)
        return found.name if found is not None else ""

    async def locations(
        self, tenant_id: UUID, *, zip_code: str = "", city: str = "", service: str = ""
    ) -> list[FoundLocation]:
        return find_locations(
            await self._branches.offices(tenant_id),
            await self._store.locations(tenant_id),
            zip_code=zip_code,
            city=city,
            service=service,
        )

    async def services(self, tenant_id: UUID) -> list[str]:
        """Every service a listed location offers, for the search's choices."""
        offices = {office.id: office for office in await self._branches.offices(tenant_id)}
        found: list[str] = []
        for location in (await self._store.locations(tenant_id)).values():
            office = offices.get(location.branch_id)
            if not location.listed or office is None or not office.active:
                continue
            for service in location.services:
                if service.casefold() not in {item.casefold() for item in found}:
                    found.append(service)
        return sorted(found, key=str.casefold)

    async def submit(
        self,
        tenant_id: UUID,
        user: ReferralUser,
        *,
        patient: PatientEntry,
        branch_id: UUID | None,
        service: str,
        files: Sequence[UploadedFile],
    ) -> SubmissionView:
        """Keep a registration and its files. It goes to Intake on Intake's next pass."""
        now = self._now()
        entry = clean_patient(patient)
        if len(files) > MAX_FILES:
            raise ValidationError(f"send at most {MAX_FILES} files with one referral")
        if sum(len(item.data) for item in files) > MAX_TOTAL_BYTES:
            raise ValidationError("the files together are larger than 25 MB")
        kinds = [check_file(item.data, item.content_type) for item in files]
        if await self._store.sent_since(tenant_id, user.id, now - DAY) >= MAX_PER_DAY:
            raise ConflictError(
                "You sent many referrals today. Please call the office to send more."
            )
        location = ""
        if branch_id is not None:
            found = next(
                (item for item in await self.locations(tenant_id) if item.branch.id == branch_id),
                None,
            )
            if found is None:
                raise ValidationError("choose one of the locations listed")
            location = found.branch.name
        submission_id = self._new_id()
        kept: list[SubmissionFile] = []
        for item, kind in zip(files, kinds, strict=True):
            file_id = self._new_id()
            key = f"intake/{tenant_id}/referrals/{submission_id}/{file_id}"
            await self._files.put(key=key, data=item.data, content_type=kind)
            kept.append(
                SubmissionFile(
                    id=file_id,
                    tenant_id=tenant_id,
                    submission_id=submission_id,
                    kind=item.kind,
                    content_type=kind,
                    size_bytes=len(item.data),
                    sha256=hashlib.sha256(item.data).hexdigest(),
                    storage_key=key,
                    created_at=now,
                    name=" ".join(item.name.split())[:200],
                )
            )
        submission = Submission(
            id=submission_id,
            tenant_id=tenant_id,
            number=number_for(submission_id),
            user_id=user.id,
            place_id=user.place_id,
            patient=entry,
            created_at=now,
            branch_id=branch_id,
            service=" ".join(service.split())[:200],
            files=tuple(kept),
        )
        await self._store.add_submission(submission)
        return SubmissionView(
            submission,
            "received",
            facility=await self.facility_name(tenant_id, user.place_id),
            location=location,
            sent_by=user.name,
        )

    async def _views(self, tenant_id: UUID, found: Sequence[Submission]) -> list[SubmissionView]:
        case_ids = [case_id for item in found for case_id in item.case_ids]
        states = await self._store.case_states(tenant_id, case_ids) if case_ids else {}
        offices = {office.id: office.name for office in await self._branches.offices(tenant_id)}
        return [
            SubmissionView(
                item,
                progress_of(item, [states[c] for c in item.case_ids if c in states]),
                location=offices.get(item.branch_id, "") if item.branch_id else "",
            )
            for item in found
        ]

    async def mine(
        self, tenant_id: UUID, user: ReferralUser, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[SubmissionView], int]:
        found, total = await self._store.submissions(
            tenant_id, user_id=user.id, limit=limit, offset=offset
        )
        return await self._views(tenant_id, found), total

    async def one(self, tenant_id: UUID, user: ReferralUser, submission_id: UUID) -> SubmissionView:
        found = await self._store.get_submission(tenant_id, submission_id)
        if found is None or found.tenant_id != tenant_id or found.user_id != user.id:
            raise NotFoundError("that referral is not one you sent")
        return (await self._views(tenant_id, [found]))[0]


# ---- the client's staff -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LocationRow:
    branch: BranchOffice
    location: ListedLocation


class ReferralStaff:
    def __init__(
        self,
        store: ReferralStore,
        files: Files,
        branches: Branches,
        facilities: Facilities,
        organizations: Organizations,
        mail: ReferralMail | None,
        *,
        portal_url: Callable[[UUID], str],
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._files = files
        self._branches = branches
        self._facilities = facilities
        self._organizations = organizations
        self._mail = mail
        self._portal_url = portal_url
        self._now = now
        self._new_id = new_id

    def portal_url(self, tenant_id: UUID) -> str:
        return self._portal_url(tenant_id)

    # ---- settings and locations ---------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> PortalSettings:
        return await self._store.settings(tenant_id)

    async def save_settings(
        self, tenant_id: UUID, by: UUID, *, enabled: bool, welcome: str
    ) -> PortalSettings:
        changed = PortalSettings(
            tenant_id=tenant_id,
            enabled=enabled,
            welcome=welcome.strip()[:1000],
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_settings(changed)
        return changed

    async def locations(self, tenant_id: UUID) -> list[LocationRow]:
        listed = await self._store.locations(tenant_id)
        return [
            LocationRow(
                office,
                listed.get(office.id) or ListedLocation(tenant_id, office.id, listed=False),
            )
            for office in sorted(
                await self._branches.offices(tenant_id), key=lambda b: b.name.casefold()
            )
        ]

    async def save_location(
        self,
        tenant_id: UUID,
        by: UUID,
        branch_id: UUID,
        *,
        listed: bool,
        services: Sequence[str],
        note: str,
    ) -> ListedLocation:
        offices = {office.id: office for office in await self._branches.offices(tenant_id)}
        office = offices.get(branch_id)
        if office is None:
            raise NotFoundError("that location is not one of your branches")
        if listed and not office.active:
            raise ValidationError("a branch that is switched off cannot be listed")
        location = clean_location(
            ListedLocation(
                tenant_id=tenant_id,
                branch_id=branch_id,
                listed=listed,
                services=tuple(services),
                note=note,
                updated_at=self._now(),
                updated_by=by,
            )
        )
        await self._store.save_location(location)
        return location

    # ---- referral sources ---------------------------------------------------------------

    async def facilities(self, tenant_id: UUID, text: str) -> list[FacilityView]:
        return await self._facilities.search(tenant_id, text, 20)

    async def users(
        self, tenant_id: UUID, *, place_id: UUID | None = None
    ) -> list[tuple[ReferralUser, str]]:
        """Each referral source with the name of their facility."""
        found = await self._store.users(tenant_id, place_id=place_id)
        names = await self._facilities.facilities(tenant_id, list({u.place_id for u in found}))
        return [
            (user, names[user.place_id].name if user.place_id in names else "") for user in found
        ]

    async def _invite(self, tenant_id: UUID, user: ReferralUser) -> ReferralUser:
        sent = False
        if self._mail is not None:
            organization = (await self._organizations.organization(tenant_id)).name
            sent = await self._mail.send_invite(
                tenant_id, user, organization, self._portal_url(tenant_id)
            )
        return replace(user, invited_at=self._now(), invite_sent=sent)

    async def invite(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        place_id: UUID,
        first_name: str,
        last_name: str,
        email: str,
        phone: str = "",
        title: str = "",
    ) -> ReferralUser:
        """Add a referral source at one facility and email them the portal's address. They
        sign in with that email and a code; nothing else is sent."""
        facility = await self._facilities.facility(tenant_id, place_id)
        if facility is None:
            raise NotFoundError("that facility is not in your directory")
        if not facility.active:
            raise ValidationError("that facility is switched off in your directory")
        user = clean_user(
            ReferralUser(
                id=self._new_id(),
                tenant_id=tenant_id,
                place_id=place_id,
                first_name=first_name,
                last_name=last_name,
                email=email,
                created_at=self._now(),
                phone=phone,
                title=title,
                created_by=by,
            )
        )
        if await self._store.user_by_email(tenant_id, user.email) is not None:
            raise ConflictError("a referral source with this email is already on file")
        await self._store.add_user(user)
        invited = await self._invite(tenant_id, user)
        await self._store.save_user(invited)
        return invited

    async def _user(self, tenant_id: UUID, user_id: UUID) -> ReferralUser:
        found = await self._store.user(tenant_id, user_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that referral source is not on file")
        return found

    async def resend_invite(self, tenant_id: UUID, user_id: UUID) -> ReferralUser:
        user = await self._user(tenant_id, user_id)
        if not user.may_sign_in:
            raise ValidationError("switch the referral source on before inviting them again")
        invited = await self._invite(tenant_id, user)
        await self._store.save_user(invited)
        return invited

    async def set_enabled(
        self, tenant_id: UUID, by: UUID, user_id: UUID, *, enabled: bool
    ) -> ReferralUser:
        """Switch a referral source off (their session ends at their next click) or back on.
        Nothing they sent is taken back."""
        user = await self._user(tenant_id, user_id)
        if enabled:
            changed = replace(
                user,
                status="active" if user.last_sign_in_at else "invited",
                disabled_at=None,
                disabled_by=None,
            )
        else:
            changed = replace(user, status="disabled", disabled_at=self._now(), disabled_by=by)
        await self._store.save_user(changed)
        return changed

    # ---- registrations ------------------------------------------------------------------

    async def _views(self, tenant_id: UUID, found: Sequence[Submission]) -> list[SubmissionView]:
        case_ids = [case_id for item in found for case_id in item.case_ids]
        states = await self._store.case_states(tenant_id, case_ids) if case_ids else {}
        offices = {office.id: office.name for office in await self._branches.offices(tenant_id)}
        places = await self._facilities.facilities(tenant_id, list({s.place_id for s in found}))
        users: dict[UUID, ReferralUser] = {}
        for item in found:
            if item.user_id not in users:
                user = await self._store.user(tenant_id, item.user_id)
                if user is not None:
                    users[item.user_id] = user
        return [
            SubmissionView(
                item,
                progress_of(item, [states[c] for c in item.case_ids if c in states]),
                facility=places[item.place_id].name if item.place_id in places else "",
                location=offices.get(item.branch_id, "") if item.branch_id else "",
                sent_by=users[item.user_id].name if item.user_id in users else "",
            )
            for item in found
        ]

    async def submissions(
        self,
        tenant_id: UUID,
        *,
        place_id: UUID | None = None,
        user_id: UUID | None = None,
        status: SubmissionStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[SubmissionView], int]:
        found, total = await self._store.submissions(
            tenant_id,
            user_id=user_id,
            place_id=place_id,
            status=status,
            limit=limit,
            offset=offset,
        )
        return await self._views(tenant_id, found), total

    async def submission(self, tenant_id: UUID, submission_id: UUID) -> SubmissionView:
        found = await self._store.get_submission(tenant_id, submission_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that referral is not in your records")
        return (await self._views(tenant_id, [found]))[0]

    async def file(
        self, tenant_id: UUID, submission_id: UUID, file_id: UUID
    ) -> tuple[SubmissionFile, bytes]:
        found = (await self.submission(tenant_id, submission_id)).submission
        item = next((f for f in found.files if f.id == file_id), None)
        if item is None:
            raise NotFoundError("that file is not on this referral")
        return item, await self._files.get(key=item.storage_key)

    async def decline(
        self, tenant_id: UUID, by: UUID, submission_id: UUID, reason: str
    ) -> SubmissionView:
        """A registration not yet in Intake is declined, with words the referral source
        reads. It does not go to Intake."""
        found = await self._store.get_submission(tenant_id, submission_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that referral is not in your records")
        text = check_decline(found, reason)
        declined = replace(
            found,
            status="declined",
            declined_at=self._now(),
            declined_by=by,
            decline_reason=text,
        )
        await self._store.save_submission(declined)
        return (await self._views(tenant_id, [declined]))[0]


# ---- into Intake -------------------------------------------------------------------------


class ReferralHandover:
    """On Intake's pass: each registration not yet in Intake becomes one referral packet
    (the registration's page, then every page uploaded) received like a fax, sorted, and its
    cases marked so that a person confirms the patient. A file the page tools cannot add to
    the packet is received on its own beside it."""

    def __init__(
        self,
        store: ReferralStore,
        intake: IntakeIn,
        cases: CaseMarks,
        files: Files,
        facilities: Facilities,
        branches: Branches,
        organizations: Organizations,
        *,
        sheets: SheetPrinter | None,
        editor: PageJoiner | None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._intake = intake
        self._cases = cases
        self._files = files
        self._facilities = facilities
        self._branches = branches
        self._organizations = organizations
        self._sheets = sheets
        self._editor = editor
        self._now = now

    async def hand_over(self, tenant_id: UUID, checkpoint: Checkpoint | None = None) -> int:
        """Hand every waiting registration to Intake. Counts those handed over."""
        handed = 0
        for submission in await self._store.waiting(tenant_id, PASS_LIMIT):

            async def run(submission: Submission = submission) -> list[UUID]:
                return await self._one(submission)

            opened = await isolated(checkpoint, "referral", submission.id, run)
            if opened is None:
                continue
            handed += 1
            for case_id in opened:

                async def go(case_id: UUID = case_id) -> None:
                    await self._intake.advance(tenant_id, case_id, checkpoint=checkpoint)

                await isolated(checkpoint, "case", case_id, go)
        return handed

    async def _sheet(self, submission: Submission) -> Sheet:
        tenant_id = submission.tenant_id
        user = await self._store.user(tenant_id, submission.user_id)
        facility = await self._facilities.facility(tenant_id, submission.place_id)
        offices = {o.id: o.name for o in await self._branches.offices(tenant_id)}
        return sheet_for(
            submission,
            organization=(await self._organizations.organization(tenant_id)).name,
            user=user,
            facility=facility.name if facility is not None else "",
            location=offices.get(submission.branch_id, "") if submission.branch_id else "",
        )

    async def _packets(self, submission: Submission, sheet: Sheet) -> list[tuple[bytes, str]]:
        """The files to receive: one packet when the page tools can make it, else the
        registration's page and each file apart."""
        first: tuple[bytes, str] = (
            (self._sheets.png(sheet), "image/png")
            if self._sheets is not None
            else (sheet_text(sheet).encode(), "text/plain")
        )
        uploads = [
            (await self._files.get(key=item.storage_key), item.content_type)
            for item in submission.files
        ]
        editor = self._editor
        if editor is None or first[1] == "text/plain":
            return [first, *uploads]
        packet, apart = first, []
        for data, kind in uploads:
            current = packet
            try:
                made = await asyncio.to_thread(
                    lambda current=current, data=data, kind=kind: editor.append(
                        current[0], current[1], other=data, other_type=kind
                    )
                )
            except DocumentReadError:
                apart.append((data, kind))
                continue
            packet = (made.data, made.content_type)
        return [packet, *apart]

    async def _one(self, submission: Submission) -> list[UUID]:
        tenant_id = submission.tenant_id
        sheet = await self._sheet(submission)
        user = await self._store.user(tenant_id, submission.user_id)
        facility = next((value for label, value in sheet.lines if label == "Facility"), "")
        sender = f"{REFERRAL_SENDER}: {user.name if user else 'referral source'}"
        if facility:
            sender = f"{sender}, {facility}"
        fax_ids: list[UUID] = []
        case_ids: list[UUID] = []
        for data, kind in await self._packets(submission, sheet):
            fax = await self._intake.receive(
                tenant_id,
                data=data,
                content_type=kind,
                source="upload",
                sender=sender,
                subject=f"Referral {submission.number}",
                cover_note=sheet_text(sheet),
            )
            fax_ids.append(fax.id)
            for case in await self._intake.sort(tenant_id, fax.id):
                current = await self._cases.get_case(tenant_id, case.id) or case
                await self._cases.save_case(
                    replace(
                        current,
                        marks=current.marks
                        | {REFERRAL_MARK, CONFIRM_PATIENT, f"{SUBMISSION_MARK}{submission.id}"},
                    )
                )
                case_ids.append(case.id)
        await self._store.save_submission(
            replace(
                submission,
                status="handed_over",
                handed_over_at=self._now(),
                fax_ids=tuple(fax_ids),
                case_ids=tuple(case_ids),
                problem="",
            )
        )
        return case_ids
