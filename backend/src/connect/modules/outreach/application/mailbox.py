"""Connecting Sam to a customer's mailbox: Google Workspace or Microsoft 365 / Outlook.

Google: the customer makes a Google Cloud OAuth client in their own Google Workspace and
enters its client id and secret here. Then a person signs in with the mailbox's Google
account and approves sending. Because the client is the customer's own and belongs to their
own organization, Google needs no review of it and shows no warning screen.

Microsoft: there is nothing to enter. A person signs in with Microsoft and approves our app
(sign-in with PKCE). Sam sends from their own mailbox, or from a shared mailbox such as
sam@company.com that they have "Send As" on. Where an organization lets only IT approve new
apps, IT gets a link to approve it once for everyone.

Secrets and refresh tokens are encrypted before they are stored, and are never sent back to
a browser. `MailAccess` is the one place the other use cases call a mailbox through, so
sending, reading replies and the summary email work the same for both providers.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import secrets as random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from connect.integrations.ports import (
    AdminConsentNeeded,
    GoogleMail,
    InboxMessage,
    MailboxAuthError,
    MicrosoftMail,
    SendAsDenied,
    SentMail,
)
from connect.modules.outreach.application.ports import (
    MailboxDirectory,
    MailboxStore,
    Secrets,
    StoredMailbox,
)
from connect.modules.outreach.domain.mailbox import (
    PERSONAL_DAILY_CAP,
    MailboxState,
    MailboxType,
    clean_client_id,
    clean_client_secret,
    clean_shared_address,
)
from connect.modules.outreach.domain.sending import compose
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.time import utcnow

STATE_PURPOSE = "google-state"
MICROSOFT_PURPOSE = "microsoft-state"
ADMIN_PURPOSE = "microsoft-admin"
PKCE_PURPOSE = "microsoft-pkce"
STATE_LIFETIME = timedelta(minutes=15)
# IT may take days to get to the approval link.
ADMIN_LIFETIME = timedelta(days=30)
CALLBACK_PATH = "/api/v1/outreach/google/callback"
MICROSOFT_CALLBACK_PATH = "/api/v1/outreach/microsoft/callback"
NOT_SWITCHED_ON = (
    "Mailbox connections are not switched on yet. Ask your administrator to set the secret "
    "key and the public address of this server."
)
MICROSOFT_OFF = "Microsoft mailboxes are not switched on for this server yet."
UNREADABLE = "The saved mailbox credentials could not be read. Connect the mailbox again."
APP_NAME = "Connect Answer"


def redirect_uri(api_public_url: str) -> str:
    """The address Google sends people back to. The customer adds it to their OAuth
    client as an authorized redirect URI, so it must match exactly."""
    return f"{api_public_url.rstrip('/')}{CALLBACK_PATH}"


def microsoft_redirect_uri(api_public_url: str) -> str:
    """Where Microsoft sends people back to. Registered once on our Entra app."""
    return f"{api_public_url.rstrip('/')}{MICROSOFT_CALLBACK_PATH}"


@dataclass(frozen=True, slots=True)
class MailboxStatus:
    # `none` until a mailbox is chosen.
    state: str
    client_id: str
    address: str
    redirect_uri: str
    # False when this server has no secret key, so nothing can be stored safely.
    available: bool
    # Whether Sam may see replies. False for a mailbox connected before reading existed.
    can_read: bool = False
    provider: str = "google"
    mailbox_type: str = "own"
    # Who signed in, when it differs from the address mail goes out from.
    connected_user: str = ""
    personal: bool = False
    # Whether Microsoft mailboxes can be connected on this server.
    microsoft_available: bool = False
    # The most Sam sends a day from this mailbox, when the mailbox sets a lower limit.
    daily_cap_limit: int | None = None


@dataclass(frozen=True, slots=True)
class ParsedState:
    tenant_id: UUID
    user_id: UUID
    expires_at: datetime
    nonce: str


@dataclass(frozen=True, slots=True)
class AdminConsent:
    """The approval link for an IT administrator, and an email to send them."""

    url: str
    subject: str
    body: str


@dataclass(frozen=True, slots=True)
class Connected:
    address: str
    # `connected`, or `needs_it_setup` when the shared mailbox may not be sent as yet.
    state: MailboxState
    message: str = ""


def make_state(
    secrets: Secrets,
    *,
    tenant_id: UUID,
    user_id: UUID,
    expires_at: datetime,
    nonce: str,
    purpose: str = STATE_PURPOSE,
) -> str:
    payload = f"{tenant_id.hex}.{user_id.hex}.{int(expires_at.timestamp())}.{nonce}"
    return f"{payload}.{secrets.sign(purpose, payload)}"


def parse_state(
    secrets: Secrets, state: str, *, now: datetime, purpose: str = STATE_PURPOSE
) -> ParsedState | None:
    """Read the `state` a provider hands back. None unless we signed it for this purpose
    and it has not expired. The public callback uses this to learn which organization it
    is for before it touches any data."""
    parts = state.split(".")
    if len(parts) != 5:
        return None
    tenant, user, expires, nonce, signature = parts
    if not secrets.verify(purpose, ".".join(parts[:4]), signature):
        return None
    try:
        parsed = ParsedState(
            tenant_id=UUID(hex=tenant),
            user_id=UUID(hex=user),
            expires_at=datetime.fromtimestamp(int(expires), UTC),
            nonce=nonce,
        )
    except ValueError:
        return None
    return parsed if parsed.expires_at > now else None


def pkce(secrets: Secrets, nonce: str) -> tuple[str, str]:
    """The PKCE verifier and its S256 challenge. The verifier is made from the one-time
    value with our key, so it is never stored and never leaves this server."""
    verifier = secrets.sign(PKCE_PURPOSE, nonce)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def _hash(nonce: str) -> str:
    return hashlib.sha256(nonce.encode()).hexdigest()


def new_nonce(mailbox_id: UUID | None = None) -> str:
    """The one-time value in a sign-in link. For an extra mailbox it starts with that
    mailbox's id, so the provider's return knows which mailbox it is for. The id is
    covered by our signature on the whole `state`, so it cannot be changed."""
    token = random.token_urlsafe(24)
    return token if mailbox_id is None else f"{mailbox_id.hex}~{token}"


def mailbox_in(nonce: str) -> UUID | None:
    """The extra mailbox a sign-in link is for, or None for the first mailbox."""
    head, sep, _ = nonce.partition("~")
    if not sep:
        return None
    try:
        return UUID(hex=head)
    except ValueError:
        return None


def admin_email(url: str) -> tuple[str, str]:
    subject = f"Please approve {APP_NAME} to send email for us"
    body = (
        "Hi,\n\n"
        f"We use {APP_NAME} for sales email. Our Microsoft 365 lets only an administrator "
        "approve new apps, so could you approve it once with this link?\n\n"
        f"{url}\n\n"
        "What it asks for, in plain English:\n"
        "- Sign you in and read your basic profile (name and email address).\n"
        "- Send email as the person who connects, or as a shared mailbox they have Send As on.\n"
        "- Read mail in that mailbox, only if we turn on reply reading. It keeps only replies "
        "to the emails it sent.\n\n"
        f"It is delegated access only: {APP_NAME} acts for the person who signs in, never for "
        "every mailbox. It never creates drafts or deletes mail. Access can be removed at any "
        "time in Entra ID under Enterprise applications.\n\n"
        "Thank you!"
    )
    return subject, body


class MailAccess:
    """Sends and reads through whichever provider the mailbox is with. Opens the stored
    secrets for one call only, and saves a refresh token the provider replaced."""

    def __init__(
        self,
        *,
        google: GoogleMail,
        microsoft: MicrosoftMail | None,
        secrets: Secrets,
        mailboxes: MailboxStore,
        directory: MailboxDirectory | None = None,
    ) -> None:
        self._google = google
        self._microsoft = microsoft
        self._secrets = secrets
        self._mailboxes = mailboxes
        self._directory = directory

    def _store(self, stored: StoredMailbox) -> MailboxStore:
        if stored.mailbox_id is None or self._directory is None:
            return self._mailboxes
        return self._directory.store(stored.mailbox_id)

    def _microsoft_ready(self) -> MicrosoftMail:
        if self._microsoft is None or not self._microsoft.configured:
            raise ServiceUnavailableError(MICROSOFT_OFF)
        return self._microsoft

    def _open(self, sealed: str) -> str:
        try:
            return self._secrets.decrypt(sealed)
        except ValueError as error:
            raise MailboxAuthError(UNREADABLE) from error

    async def _keep_rotated(self, stored: StoredMailbox, rotated: list[str]) -> None:
        """Save the newest refresh token Microsoft handed out during the call. The vendor
        call runs in a worker thread, so it only collects tokens; saving happens here,
        also when the call failed after a rotation (the old token no longer works)."""
        if rotated:
            await self._store(stored).save_refresh(
                stored.tenant_id, self._secrets.encrypt(rotated[-1])
            )

    @staticmethod
    def _send_as(stored: StoredMailbox) -> str:
        return stored.address if stored.mailbox_type == "shared" else ""

    async def _refresh(self, stored: StoredMailbox) -> str:
        """The newest saved refresh token: Microsoft may have replaced it since `stored`
        was read, earlier in the same run."""
        latest = (
            await self._store(stored).get(stored.tenant_id)
            if stored.provider == "microsoft"
            else None
        )
        return self._open((latest or stored).refresh_token_sealed)

    async def send(self, stored: StoredMailbox, raw: bytes, *, thread_id: str = "") -> SentMail:
        """`thread_id`: Gmail's conversation to send into (a threaded follow-up or an
        answer). Microsoft threads by the message's own `In-Reply-To` and `References`."""
        refresh = await self._refresh(stored)
        if stored.provider == "microsoft":
            rotated: list[str] = []
            try:
                return await asyncio.to_thread(
                    self._microsoft_ready().send,
                    refresh_token=refresh,
                    raw=raw,
                    mailbox=self._send_as(stored),
                    rotated=rotated.append,
                )
            finally:
                await self._keep_rotated(stored, rotated)
        return await asyncio.to_thread(
            self._google.send,
            client_id=stored.client_id,
            client_secret=self._open(stored.client_secret_sealed),
            refresh_token=refresh,
            raw=raw,
            **({"thread_id": thread_id} if thread_id else {}),
        )

    async def inbox(
        self,
        stored: StoredMailbox,
        *,
        after: datetime,
        limit: int,
        folder: Literal["inbox", "sent"] = "inbox",
    ) -> list[InboxMessage]:
        refresh = await self._refresh(stored)
        if stored.provider == "microsoft":
            rotated: list[str] = []
            try:
                return await asyncio.to_thread(
                    self._microsoft_ready().inbox_since,
                    refresh_token=refresh,
                    after=after,
                    limit=limit,
                    folder=folder,
                    mailbox=self._send_as(stored),
                    rotated=rotated.append,
                )
            finally:
                await self._keep_rotated(stored, rotated)
        return await asyncio.to_thread(
            self._google.inbox_since,
            client_id=stored.client_id,
            client_secret=self._open(stored.client_secret_sealed),
            refresh_token=refresh,
            after=after,
            limit=limit,
            folder=folder,
        )


def provider_name(stored: StoredMailbox | None) -> str:
    return "Microsoft" if stored is not None and stored.provider == "microsoft" else "Google"


class MailboxDesk:
    def __init__(
        self,
        *,
        mailboxes: MailboxStore,
        google: GoogleMail,
        secrets: Secrets | None,
        api_public_url: str,
        microsoft: MicrosoftMail | None = None,
        clock: Callable[[], datetime] | None = None,
        directory: MailboxDirectory | None = None,
    ) -> None:
        """`directory` holds the extra mailboxes (t_0066). Every method below works on
        the first mailbox unless it is given `mailbox_id`."""
        self._directory = directory
        self._mailboxes = mailboxes
        self._google = google
        self._microsoft = microsoft
        self._secrets = secrets
        self._redirect = redirect_uri(api_public_url)
        self._microsoft_redirect = microsoft_redirect_uri(api_public_url)
        self._clock = clock or utcnow

    @property
    def available(self) -> bool:
        return self._secrets is not None

    @property
    def microsoft_available(self) -> bool:
        return (
            self._secrets is not None and self._microsoft is not None and self._microsoft.configured
        )

    def _need_secrets(self) -> Secrets:
        if self._secrets is None:
            raise ServiceUnavailableError(NOT_SWITCHED_ON)
        return self._secrets

    def _need_microsoft(self) -> tuple[Secrets, MicrosoftMail]:
        secrets = self._need_secrets()
        if self._microsoft is None or not self._microsoft.configured:
            raise ServiceUnavailableError(MICROSOFT_OFF)
        return secrets, self._microsoft

    def _for(self, mailbox_id: UUID | None) -> MailboxStore:
        if mailbox_id is None:
            return self._mailboxes
        if self._directory is None:
            raise NotFoundError("that mailbox was not found")
        return self._directory.store(mailbox_id)

    async def _known(self, tenant_id: UUID, mailbox_id: UUID | None) -> MailboxStore:
        """The store for this mailbox, after checking it is this organization's."""
        if mailbox_id is not None and (
            self._directory is None or await self._directory.get(tenant_id, mailbox_id) is None
        ):
            raise NotFoundError("that mailbox was not found")
        return self._for(mailbox_id)

    @staticmethod
    def _administrator(administrator: bool, action: str) -> None:
        if not administrator:
            raise PermissionDeniedError(f"only a tenant administrator can {action}")

    async def status(self, tenant_id: UUID, mailbox_id: UUID | None = None) -> MailboxStatus:
        stored = await (await self._known(tenant_id, mailbox_id)).get(tenant_id)
        connected_user = ""
        if stored is not None and stored.connected_user != stored.address:
            connected_user = stored.connected_user
        return MailboxStatus(
            state="none" if stored is None else stored.state,
            client_id="" if stored is None else stored.client_id,
            address="" if stored is None else stored.address,
            redirect_uri=self._redirect,
            available=self.available,
            can_read=stored is not None and stored.state == "connected" and stored.can_read,
            provider="google" if stored is None else stored.provider,
            mailbox_type="own" if stored is None else stored.mailbox_type,
            connected_user=connected_user,
            personal=stored is not None and stored.personal,
            microsoft_available=self.microsoft_available,
            daily_cap_limit=PERSONAL_DAILY_CAP if stored is not None and stored.personal else None,
        )

    async def _no_other_provider(
        self, tenant_id: UUID, wanted: str, mailbox_id: UUID | None = None
    ) -> None:
        stored = await self._for(mailbox_id).get(tenant_id)
        if stored is not None and stored.provider != wanted and stored.state != "app_saved":
            raise ConflictError(
                f"Disconnect the {provider_name(stored)} mailbox first, then connect this one."
            )

    # Google

    async def save_app(
        self,
        tenant_id: UUID,
        *,
        administrator: bool,
        client_id: str,
        client_secret: str,
        mailbox_id: UUID | None = None,
    ) -> MailboxStatus:
        """Keep the customer's Google client id and secret. Saving new ones signs the
        mailbox out, because the old sign-in belongs to the old client."""
        self._administrator(administrator, "change the mailbox")
        secrets = self._need_secrets()
        store = await self._known(tenant_id, mailbox_id)
        await self._no_other_provider(tenant_id, "google", mailbox_id)
        await store.save_app(
            tenant_id,
            client_id=clean_client_id(client_id),
            client_secret_sealed=secrets.encrypt(clean_client_secret(client_secret)),
            now=self._clock(),
        )
        return await self.status(tenant_id, mailbox_id)

    async def start(
        self,
        tenant_id: UUID,
        *,
        administrator: bool,
        user_id: UUID,
        mailbox_id: UUID | None = None,
    ) -> str:
        """Where to send the person to approve. The link works once, for 15 minutes."""
        self._administrator(administrator, "connect the mailbox")
        secrets = self._need_secrets()
        store = await self._known(tenant_id, mailbox_id)
        stored = await store.get(tenant_id)
        if stored is None or stored.provider != "google":
            raise ConflictError("enter your Google client ID and secret first")
        now = self._clock()
        expires = now + STATE_LIFETIME
        nonce = new_nonce(mailbox_id)
        await store.begin_connect(tenant_id, pending_hash=_hash(nonce), expires=expires, now=now)
        return self._google.consent_url(
            client_id=stored.client_id,
            redirect_uri=self._redirect,
            state=make_state(
                secrets, tenant_id=tenant_id, user_id=user_id, expires_at=expires, nonce=nonce
            ),
        )

    async def _claim(
        self, secrets: Secrets, state: str, purpose: str
    ) -> tuple[ParsedState, StoredMailbox]:
        """The sign-in this `state` belongs to, used up so the link works once."""
        now = self._clock()
        parsed = parse_state(secrets, state, now=now, purpose=purpose)
        if parsed is None:
            raise ValidationError("This sign-in link has expired. Start again.")
        store = self._for(mailbox_in(parsed.nonce))
        stored = await store.get(parsed.tenant_id)
        if (
            stored is None
            or not stored.pending_hash
            or stored.pending_expires is None
            or stored.pending_expires <= now
            or not hmac.compare_digest(stored.pending_hash, _hash(parsed.nonce))
        ):
            raise ValidationError("This sign-in link was already used or has expired. Start again.")
        # One use only, whatever happens next.
        await store.clear_pending(parsed.tenant_id)
        return parsed, stored

    async def finish(self, state: str, code: str) -> str:
        """Called when Google sends the person back. Returns the connected address.
        Raises `ValidationError` with a sentence for the customer when it cannot connect."""
        secrets = self._need_secrets()
        parsed, stored = await self._claim(secrets, state, STATE_PURPOSE)
        if stored.provider != "google":
            raise ValidationError("This sign-in link was already used or has expired. Start again.")
        try:
            secret = secrets.decrypt(stored.client_secret_sealed)
            connection = await asyncio.to_thread(
                self._google.connect,
                client_id=stored.client_id,
                client_secret=secret,
                redirect_uri=self._redirect,
                code=code,
            )
        except MailboxAuthError as error:
            raise ValidationError(str(error)) from error
        except ValueError as error:
            raise ValidationError(UNREADABLE) from error
        await self._for(mailbox_in(parsed.nonce)).complete_connect(
            parsed.tenant_id,
            refresh_token_sealed=secrets.encrypt(connection.refresh_token),
            address=connection.address,
            can_read=connection.can_read,
            now=self._clock(),
            connected_user=connection.address,
        )
        return connection.address

    # Microsoft

    async def start_microsoft(
        self,
        tenant_id: UUID,
        *,
        administrator: bool,
        user_id: UUID,
        mailbox_type: MailboxType,
        shared_address: str = "",
        read_replies: bool = True,
        login_hint: str = "",
        mailbox_id: UUID | None = None,
    ) -> str:
        """Where to send the person to sign in with Microsoft. The link works once, for 15
        minutes. Signing in again keeps the old connection until the new one finishes."""
        self._administrator(administrator, "connect the mailbox")
        secrets, microsoft = self._need_microsoft()
        store = await self._known(tenant_id, mailbox_id)
        await self._no_other_provider(tenant_id, "microsoft", mailbox_id)
        shared = mailbox_type == "shared"
        address = clean_shared_address(shared_address) if shared else ""
        hint = login_hint.strip().lower()
        if hint and "@" not in hint:
            hint = ""
        stored = await store.get(tenant_id)
        again = (
            stored is not None
            and stored.provider == "microsoft"
            and bool(stored.refresh_token_sealed)
        )
        now = self._clock()
        expires = now + STATE_LIFETIME
        nonce = new_nonce(mailbox_id)
        await store.begin_microsoft(
            tenant_id,
            mailbox_type=mailbox_type,
            address=address,
            wants_read=read_replies,
            pending_hash=_hash(nonce),
            expires=expires,
            now=now,
        )
        _, challenge = pkce(secrets, nonce)
        return microsoft.consent_url(
            redirect_uri=self._microsoft_redirect,
            state=make_state(
                secrets,
                tenant_id=tenant_id,
                user_id=user_id,
                expires_at=expires,
                nonce=nonce,
                purpose=MICROSOFT_PURPOSE,
            ),
            code_challenge=challenge,
            read=read_replies,
            shared=shared,
            login_hint=hint,
            again=again,
        )

    async def finish_microsoft(self, state: str, code: str) -> Connected:
        """Called when Microsoft sends the person back with a code. Raises
        `ValidationError` with a sentence for the customer when it cannot connect."""
        secrets, microsoft = self._need_microsoft()
        parsed, stored = await self._claim(secrets, state, MICROSOFT_PURPOSE)
        if stored.provider != "microsoft":
            raise ValidationError("This sign-in link was already used or has expired. Start again.")
        verifier, _ = pkce(secrets, parsed.nonce)
        shared = stored.mailbox_type == "shared"
        try:
            connection = await asyncio.to_thread(
                microsoft.connect,
                redirect_uri=self._microsoft_redirect,
                code=code,
                code_verifier=verifier,
                shared=shared,
            )
        except MailboxAuthError as error:
            raise ValidationError(str(error)) from error
        address = stored.address if shared else connection.signed_in
        if shared and connection.personal:
            raise ValidationError(
                "A personal Outlook.com account cannot send as a shared mailbox. Sign in with "
                "your work account."
            )
        state_now: MailboxState = "connected"
        message = ""
        if shared:
            state_now, message = await self._probe(
                microsoft, connection.refresh_token, address, connection.signed_in
            )
        await self._for(mailbox_in(parsed.nonce)).complete_connect(
            parsed.tenant_id,
            refresh_token_sealed=secrets.encrypt(connection.refresh_token),
            address=address,
            can_read=connection.can_read and stored.wants_read,
            now=self._clock(),
            connected_user=connection.signed_in,
            personal=connection.personal,
            state=state_now,
        )
        return Connected(address=address, state=state_now, message=message)

    async def _probe(
        self, microsoft: MicrosoftMail, refresh: str, shared: str, person: str
    ) -> tuple[MailboxState, str]:
        """Send one short email from the shared mailbox to the person, to learn now whether
        they may send as it, rather than on the first real send."""
        raw = compose(
            from_address=shared,
            from_name="Sam",
            to=person,
            subject=f"Sam can send from {shared}",
            body=(
                f"This is a check from {APP_NAME}. Sam can send email from {shared}.\n\n"
                "You don't need to do anything."
            ),
        )
        try:
            await asyncio.to_thread(microsoft.send, refresh_token=refresh, raw=raw, mailbox=shared)
        except SendAsDenied as error:
            return "needs_it_setup", str(error)
        except MailboxAuthError as error:
            raise ValidationError(str(error)) from error
        except ServiceUnavailableError:
            # Microsoft was busy. The first real send will tell.
            return "connected", ""
        return "connected", ""

    async def check_shared(
        self, tenant_id: UUID, *, administrator: bool, mailbox_id: UUID | None = None
    ) -> MailboxStatus:
        """After IT gives "Send As" on the shared mailbox: try again."""
        self._administrator(administrator, "check the mailbox")
        secrets, microsoft = self._need_microsoft()
        store = await self._known(tenant_id, mailbox_id)
        stored = await store.get(tenant_id)
        if stored is None or stored.provider != "microsoft" or stored.mailbox_type != "shared":
            raise ConflictError("connect a shared Microsoft mailbox first")
        if stored.state not in ("needs_it_setup", "connected"):
            raise ConflictError("Connect the mailbox again.")
        try:
            refresh = secrets.decrypt(stored.refresh_token_sealed)
        except ValueError as error:
            raise ValidationError(UNREADABLE) from error
        state_now, message = await self._probe(
            microsoft, refresh, stored.address, stored.connected_user
        )
        await store.set_state(tenant_id, state_now, now=self._clock())
        if message:
            raise ConflictError(message)
        return await self.status(tenant_id, mailbox_id)

    async def refused_microsoft(self, state: str, error: str, description: str) -> MailboxAuthError:
        """Microsoft sent the person back without a code. Uses up the link and says why."""
        secrets, microsoft = self._need_microsoft()
        parsed = parse_state(secrets, state, now=self._clock(), purpose=MICROSOFT_PURPOSE)
        if parsed is not None:
            await self._for(mailbox_in(parsed.nonce)).clear_pending(parsed.tenant_id)
        return microsoft.refusal(error, description)

    def admin_consent(self, tenant_id: UUID, *, administrator: bool, user_id: UUID) -> AdminConsent:
        """The link an IT administrator opens to approve Sam for the whole organization,
        and an email asking them to."""
        self._administrator(administrator, "ask IT to approve the app")
        secrets, microsoft = self._need_microsoft()
        expires = self._clock() + ADMIN_LIFETIME
        url = microsoft.admin_consent_url(
            redirect_uri=self._microsoft_redirect,
            state=make_state(
                secrets,
                tenant_id=tenant_id,
                user_id=user_id,
                expires_at=expires,
                nonce=random.token_urlsafe(12),
                purpose=ADMIN_PURPOSE,
            ),
        )
        subject, body = admin_email(url)
        return AdminConsent(url=url, subject=subject, body=body)

    def admin_returned(self, state: str) -> bool:
        """Whether this is our own approval link coming back from Microsoft."""
        if self._secrets is None:
            return False
        return (
            parse_state(self._secrets, state, now=self._clock(), purpose=ADMIN_PURPOSE) is not None
        )

    async def disconnect(
        self, tenant_id: UUID, *, administrator: bool, mailbox_id: UUID | None = None
    ) -> MailboxStatus:
        """Forget the mailbox and its sign-in. The customer can also take access away at
        myaccount.google.com/permissions or myapps.microsoft.com. An extra mailbox keeps
        its name and sending details until it is removed."""
        self._administrator(administrator, "disconnect the mailbox")
        await (await self._known(tenant_id, mailbox_id)).delete(tenant_id)
        return await self.status(tenant_id, mailbox_id)


def admin_consent_needed(error: MailboxAuthError) -> bool:
    return isinstance(error, AdminConsentNeeded)
