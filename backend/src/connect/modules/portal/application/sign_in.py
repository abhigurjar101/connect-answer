"""Signing a patient, or a caregiver, in to the portal with a one-time code."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid4

import structlog

from connect.integrations.ports import Captcha, OutsideSystemError
from connect.modules.portal.application.links import SecureLinkService
from connect.modules.portal.application.ports import (
    Match,
    Patients,
    PortalStore,
    Sender,
    SignedIn,
    Started,
)
from connect.modules.portal.domain.links import new_token, token_hash
from connect.modules.portal.domain.requests import may_sign_in
from connect.modules.portal.domain.sign_in import (
    CAPTCHA,
    CODE_DONE,
    CODE_LIFE,
    RESEND_AFTER,
    SENT,
    SESSION_ENDED,
    SESSION_LONGEST,
    WRONG_CODE,
    Account,
    AddressKind,
    Challenge,
    Session,
    address_of,
    birth_date,
    chosen,
    code_hash,
    lock_reason,
    masked,
    new_code,
    send_refusal,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    UnauthorizedError,
    ValidationError,
)
from connect.platform.common.time import utcnow

log = structlog.get_logger(__name__)

INVITE = "portal.invite"
"""The purpose of the secure link an invitation carries."""


class PortalSignIn:
    def __init__(
        self,
        store: PortalStore,
        patients: Patients,
        sender: Sender | None,
        links: SecureLinkService,
        *,
        captcha: Captcha | None = None,
        show_codes: bool = False,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        """`show_codes` is for a developer's machine, where nothing is really sent: the code
        is then returned to the page. Without a `captcha` the rate limits alone apply."""
        self._store = store
        self._patients = patients
        self._sender = sender
        self._links = links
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

    async def _human(self, tenant_id: UUID, token: str, caller: str, caller_print: bytes) -> None:
        captcha = self._captcha
        if captcha is None:
            return
        try:
            good = await asyncio.to_thread(lambda: captcha.verify(token=token, caller=caller))
        except OutsideSystemError:
            # The vendor did not answer: the rate limits still apply.
            log.warning("portal.captcha_unavailable", tenant_id=str(tenant_id))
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

    async def _allowed(self, tenant_id: UUID, match: Match) -> tuple[UUID, ...]:
        if not match.contact_ids:
            return ()
        settings = await self._store.settings(tenant_id)
        accesses = await self._store.accesses(tenant_id, match.contact_ids)
        return tuple(cid for cid in match.contact_ids if may_sign_in(settings, accesses.get(cid)))

    async def start(
        self,
        tenant_id: UUID,
        *,
        kind: str,
        address: str,
        dob: str,
        captcha: str,
        caller: str,
        link_id: UUID | None = None,
    ) -> Started:
        """Send a code when the details match a patient who may sign in. The answer is the
        same when nothing matched."""
        address_kind, wanted = address_of(kind, address)
        birth = birth_date(dob)
        now = self._now()
        caller_print = await self._store.fingerprint(tenant_id, "caller", caller)
        await self._human(tenant_id, captcha, caller, caller_print)
        lookup = await self._store.fingerprint(tenant_id, address_kind, wanted)
        refused = send_refusal(await self._store.counts(tenant_id, lookup, caller_print, now), now)
        if refused:
            raise ConflictError(refused)
        match = await self._patients.match(tenant_id, birth, address_kind, wanted)
        allowed = await self._allowed(tenant_id, match)
        challenge_id = self._new_id()
        code = new_code()
        challenge = Challenge(
            id=challenge_id,
            tenant_id=tenant_id,
            address_kind=address_kind,
            address_lookup=lookup,
            code_hash=code_hash(challenge_id, code),
            contact_ids=allowed,
            created_at=now,
            expires_at=now + CODE_LIFE,
            sent_at=now,
            link_id=link_id,
        )
        await self._store.add_challenge(challenge)
        sent = False
        if allowed and match.send_to is not None:
            sent = await self._send(challenge, match.send_to, wanted, code, attempt=0)
        await self._store.add_event(
            tenant_id,
            address=lookup,
            caller=caller_print,
            outcome="sent" if sent else "no_match",
            at=now,
        )
        return Started(
            challenge_id=challenge_id,
            sent_to=masked(address_kind, wanted),
            resend_after_seconds=int(RESEND_AFTER.total_seconds()),
            message=SENT,
            local_code=code if sent and self._show_codes else "",
        )

    async def _send(
        self, challenge: Challenge, contact_id: UUID, address: str, code: str, *, attempt: int
    ) -> bool:
        if self._sender is None:
            return False
        return await self._sender.send_code(
            challenge.tenant_id,
            contact_id,
            challenge.address_kind,
            address,
            code,
            challenge.id,
            attempt,
        )

    async def start_from_invite(
        self, tenant_id: UUID, *, token: str, dob: str, captcha: str, caller: str
    ) -> Started:
        """An invitation link: the code goes to the phone (else the email) on file for the
        patient it was sent to, after the date of birth is checked like any other try."""
        link = await self._links.open(tenant_id, token, INVITE)
        on_file = await self._patients.on_file(tenant_id, link.contact_id)
        kind: AddressKind = "text" if on_file.text else "email"
        address = on_file.text or on_file.email
        if not on_file.found or not address:
            raise ConflictError("We could not find where to send a code. Please call the office.")
        return await self.start(
            tenant_id,
            kind=kind,
            address=address,
            dob=dob,
            captcha=captcha,
            caller=caller,
            link_id=link.id,
        )

    async def resend(
        self, tenant_id: UUID, challenge_id: UUID, *, address: str, caller: str
    ) -> Started:
        """Send the same request again with a new code, after a minute. The person gives the
        phone or email again; it must be the one the first code went to."""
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
        if found.contact_ids:
            match = await self._send_target(found, wanted)
            if match is not None:
                sent = await self._send(again, match, wanted, code, attempt=again.send_count - 1)
        await self._store.add_event(
            tenant_id,
            address=lookup,
            caller=caller_print,
            outcome="sent" if sent else "no_match",
            at=now,
        )
        return Started(
            challenge_id=found.id,
            sent_to=masked(kind, wanted),
            resend_after_seconds=int(RESEND_AFTER.total_seconds()),
            message=SENT,
            local_code=code if sent and self._show_codes else "",
        )

    async def _send_target(self, challenge: Challenge, address: str) -> UUID | None:
        """The contact whose phone or email it is, found again from a patient of the
        challenge's date of birth."""
        on_file = await self._patients.on_file(challenge.tenant_id, challenge.contact_ids[0])
        if not on_file.found or not on_file.dob:
            return None
        match = await self._patients.match(
            challenge.tenant_id, on_file.dob, challenge.address_kind, address
        )
        return match.send_to

    async def verify(
        self, tenant_id: UUID, challenge_id: UUID, *, code: str, caller: str
    ) -> SignedIn:
        """A right code begins a session. A wrong one counts against the phone or email."""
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
        right = bool(found.contact_ids) and code_hash(found.id, code) == found.code_hash
        if not right:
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
        if found.link_id is not None:
            await self._links.use(tenant_id, found.link_id)
        account = await self._account(found, now)
        token = new_token()
        session = Session(
            id=self._new_id(),
            tenant_id=tenant_id,
            account_id=account.id,
            token_hash=token_hash(token),
            contact_ids=found.contact_ids,
            created_at=now,
            last_seen_at=now,
            expires_at=now + SESSION_LONGEST,
            contact_id=chosen(found.contact_ids, None),
        )
        await self._store.add_session(session)
        await self._store.add_event(
            tenant_id,
            address=found.address_lookup,
            caller=caller_print,
            outcome="signed_in",
            at=now,
        )
        return SignedIn(token, session)

    async def _account(self, challenge: Challenge, now: datetime) -> Account:
        found = await self._store.account(
            challenge.tenant_id, challenge.address_kind, challenge.address_lookup
        )
        account = (
            replace(found, last_sign_in_at=now)
            if found is not None
            else Account(
                id=self._new_id(),
                tenant_id=challenge.tenant_id,
                address_kind=challenge.address_kind,
                address_lookup=challenge.address_lookup,
                created_at=now,
                last_sign_in_at=now,
            )
        )
        await self._store.save_account(account)
        return account

    async def session(self, tenant_id: UUID, token: str) -> Session:
        """The live session this token is, kept alive by its use. Anything else is 401."""
        if not token:
            raise UnauthorizedError(SESSION_ENDED)
        found = await self._store.session_by_token(tenant_id, token_hash(token))
        now = self._now()
        if found is None or found.tenant_id != tenant_id or not found.alive(now):
            raise UnauthorizedError(SESSION_ENDED)
        settings = await self._store.settings(tenant_id)
        accesses = await self._store.accesses(tenant_id, found.contact_ids)
        still = tuple(cid for cid in found.contact_ids if may_sign_in(settings, accesses.get(cid)))
        if not still:
            await self._store.save_session(replace(found, ended_at=now))
            raise UnauthorizedError(SESSION_ENDED)
        current = found.contact_id if found.contact_id in still else chosen(still, None)
        touched = replace(found, last_seen_at=now, contact_ids=still, contact_id=current)
        await self._store.save_session(touched)
        return touched

    async def choose(self, tenant_id: UUID, token: str, contact_id: UUID) -> Session:
        """A caregiver picks which patient to act for."""
        found = await self.session(tenant_id, token)
        if contact_id not in found.contact_ids:
            raise NotFoundError("that patient is not one you can act for")
        changed = replace(found, contact_id=contact_id)
        await self._store.save_session(changed)
        return changed

    async def end(self, tenant_id: UUID, token: str) -> None:
        if not token:
            return
        found = await self._store.session_by_token(tenant_id, token_hash(token))
        if found is not None and found.ended_at is None:
            await self._store.save_session(replace(found, ended_at=self._now()))

    async def names(self, tenant_id: UUID, contact_ids: Sequence[UUID]) -> list[tuple[UUID, str]]:
        """The patients a session may act for, by first name and last initial."""
        found = await self._patients.names(tenant_id, contact_ids)
        return [
            (cid, f"{found[cid].first_name} {found[cid].last_initial}.".strip())
            for cid in contact_ids
            if cid in found
        ]
