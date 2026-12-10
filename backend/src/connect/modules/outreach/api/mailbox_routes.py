"""The mailbox (Google or Microsoft), sending, and the public routes that go with them.

Signed-in routes are under `/tenants/{id}/sales-agent`. The public ones are Google's and
Microsoft's return addresses after someone approves, and the unsubscribe link in every
email.
"""

from __future__ import annotations

from datetime import datetime
from html import escape
from typing import Annotated, Literal
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from connect.modules.outreach.api.dependencies import (
    ClientSales,
    OutreachRuntime,
    get_outreach_runtime,
    get_paid_sales,
    tenant_session,
)
from connect.modules.outreach.api.permissions import (
    CHANGE_EMAILS,
    CHANGE_MAILBOX,
    CHANGE_SENDING,
    SEE_MAILBOX,
    SEE_SENDING,
)
from connect.modules.outreach.application.mailbox import (
    ADMIN_PURPOSE,
    MICROSOFT_PURPOSE,
    AdminConsent,
    MailboxDesk,
    MailboxStatus,
    admin_consent_needed,
    mailbox_in,
    parse_state,
)
from connect.modules.outreach.application.sender import RunResult, SendOverview
from connect.modules.outreach.application.unsubscribe import UnsubscribeDesk, parse_token
from connect.modules.outreach.domain.sending import Send
from connect.modules.outreach.infrastructure.mailboxes import SqlMailboxDirectory
from connect.modules.outreach.infrastructure.repository import (
    SqlAgentStore,
    SqlLeadStore,
    SqlMailboxStore,
)
from connect.platform.auth.dependencies import get_request_settings
from connect.platform.common.errors import ValidationError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings

router = APIRouter(prefix="/tenants/{tenant_id}/sales-agent", tags=["sales-agent"])
public_router = APIRouter(prefix="/outreach", tags=["outreach-public"])

Client = Annotated[ClientSales, Depends(get_paid_sales)]


class MailboxResponse(BaseModel):
    """The mailbox. The client secret and refresh token are never in it."""

    # none, app_saved, connected, or needs_reconnect
    state: str
    client_id: str
    # The connected mailbox's address, or empty.
    address: str
    # The address to add to the Google OAuth client as an authorized redirect URI.
    redirect_uri: str
    # False when this server cannot store secrets safely yet.
    available: bool
    # Whether Sam may see replies. False until the person approves it.
    can_read: bool
    # google or microsoft
    provider: str = "google"
    # own, or shared: a shared mailbox the person sends as.
    mailbox_type: str = "own"
    # Who signed in, when that is not the address mail goes out from.
    connected_user: str = ""
    # A personal Outlook.com or Hotmail account: Sam sends fewer emails a day from it.
    personal: bool = False
    # Whether Microsoft mailboxes can be connected on this server.
    microsoft_available: bool = False
    # The most Sam sends a day from this mailbox, when the mailbox sets a lower limit.
    daily_cap_limit: int | None = None

    @classmethod
    def of(cls, status: MailboxStatus) -> MailboxResponse:
        return cls(
            state=status.state,
            client_id=status.client_id,
            address=status.address,
            redirect_uri=status.redirect_uri,
            available=status.available,
            can_read=status.can_read,
            provider=status.provider,
            mailbox_type=status.mailbox_type,
            connected_user=status.connected_user,
            personal=status.personal,
            microsoft_available=status.microsoft_available,
            daily_cap_limit=status.daily_cap_limit,
        )


class MailboxAppBody(BaseModel):
    client_id: str = Field(max_length=400)
    client_secret: str = Field(max_length=400)


class MicrosoftConnectBody(BaseModel):
    """How to connect a Microsoft mailbox."""

    # own: send from the mailbox of whoever signs in. shared: send from a shared
    # mailbox, such as sam@company.com, that they have "Send As" on.
    mailbox_type: Literal["own", "shared"] = "own"
    shared_address: str = Field(default="", max_length=320)
    # Ask for permission to read replies too. Without it Sam only sends.
    read_replies: bool = True
    # Fills in the address on Microsoft's sign-in page.
    login_hint: str = Field(default="", max_length=320)


class AdminConsentResponse(BaseModel):
    """For an organization where only IT may approve new apps: the link IT opens to
    approve Sam once, and an email to send them."""

    url: str
    subject: str
    body: str

    @classmethod
    def of(cls, consent: AdminConsent) -> AdminConsentResponse:
        return cls(url=consent.url, subject=consent.subject, body=consent.body)


class ConnectResponse(BaseModel):
    """Where to send the person so they can approve sending from their mailbox."""

    url: str


class SendRowResponse(BaseModel):
    id: UUID
    to_address: str
    subject: str
    status: str
    is_test: bool
    error: str
    created_at: datetime

    @classmethod
    def of(cls, send: Send) -> SendRowResponse:
        return cls(
            id=send.id,
            to_address=send.to_address,
            subject=send.subject,
            status=send.status,
            is_test=send.is_test,
            error=send.error,
            created_at=send.created_at,
        )


class SendOverviewResponse(BaseModel):
    # What stops a run now, each as a sentence the customer can act on.
    blockers: list[str]
    test_mode: bool
    test_address: str
    # Leads with no real email yet.
    waiting: int
    follow_ups_due: int
    running: bool
    mode: str
    sent_today: int
    daily_cap: int
    remaining_today: int
    # How many emails the next run would try to send.
    next_run: int
    recent: list[SendRowResponse]
    # What stops "Send me a test email". A test needs less than a run.
    test_blockers: list[str] = Field(default_factory=lambda: [])

    @classmethod
    def of(cls, overview: SendOverview) -> SendOverviewResponse:
        return cls(
            blockers=list(overview.blockers),
            test_mode=overview.test_mode,
            test_address=overview.test_address,
            waiting=overview.waiting,
            follow_ups_due=overview.follow_ups_due,
            running=overview.running,
            mode=overview.mode,
            sent_today=overview.sent_today,
            daily_cap=overview.daily_cap,
            remaining_today=overview.remaining_today,
            next_run=overview.next_run,
            recent=[SendRowResponse.of(item) for item in overview.recent],
            test_blockers=list(overview.test_blockers),
        )


class RunResponse(BaseModel):
    sent: int
    failed: int
    # Left out because a blank in their details would have made the email read wrongly.
    skipped: int
    # Why the run stopped early, or empty.
    stopped: str
    test: bool
    remaining_today: int
    overview: SendOverviewResponse

    @classmethod
    def of(cls, result: RunResult, overview: SendOverview) -> RunResponse:
        return cls(
            sent=result.sent,
            failed=result.failed,
            skipped=result.skipped,
            stopped=result.stopped,
            test=result.test,
            remaining_today=result.remaining_today,
            overview=SendOverviewResponse.of(overview),
        )


class TestSendResponse(BaseModel):
    to_address: str


@router.get("/mailbox", **SEE_MAILBOX)
async def get_mailbox(client: Client) -> MailboxResponse:
    return MailboxResponse.of(await client.mailbox.status(client.tenant_id))


@router.put("/mailbox/app", **CHANGE_MAILBOX)
async def save_mailbox_app(body: MailboxAppBody, client: Client) -> MailboxResponse:
    """Keep the customer's Google client id and secret, encrypted. The secret is never
    sent back."""
    return MailboxResponse.of(
        await client.mailbox.save_app(
            client.tenant_id,
            administrator=client.actor.administrator,
            client_id=body.client_id,
            client_secret=body.client_secret,
        )
    )


@router.post("/mailbox/connect", **CHANGE_MAILBOX)
async def connect_mailbox(client: Client) -> ConnectResponse:
    """The link to Google's approval page. It works once, for 15 minutes. Google sends
    the person back to the API, which sends them on to the app."""
    return ConnectResponse(
        url=await client.mailbox.start(
            client.tenant_id,
            administrator=client.actor.administrator,
            user_id=client.actor.user_id,
        )
    )


@router.post("/mailbox/microsoft/connect", **CHANGE_MAILBOX)
async def connect_microsoft_mailbox(body: MicrosoftConnectBody, client: Client) -> ConnectResponse:
    """The link to Microsoft's sign-in page. It works once, for 15 minutes. Microsoft
    sends the person back to the API, which sends them on to the app."""
    return ConnectResponse(
        url=await client.mailbox.start_microsoft(
            client.tenant_id,
            administrator=client.actor.administrator,
            user_id=client.actor.user_id,
            mailbox_type=body.mailbox_type,
            shared_address=body.shared_address,
            read_replies=body.read_replies,
            login_hint=body.login_hint,
        )
    )


@router.get("/mailbox/microsoft/admin-consent", **CHANGE_MAILBOX)
def microsoft_admin_consent(client: Client) -> AdminConsentResponse:
    """The approval link for IT, and a ready-made email asking them to use it."""
    return AdminConsentResponse.of(
        client.mailbox.admin_consent(
            client.tenant_id,
            administrator=client.actor.administrator,
            user_id=client.actor.user_id,
        )
    )


@router.post("/mailbox/microsoft/check", **CHANGE_MAILBOX)
async def check_shared_mailbox(client: Client) -> MailboxResponse:
    """Once IT has given "Send As" on the shared mailbox: try sending as it again."""
    return MailboxResponse.of(
        await client.mailbox.check_shared(
            client.tenant_id, administrator=client.actor.administrator
        )
    )


@router.delete("/mailbox", **CHANGE_MAILBOX)
async def disconnect_mailbox(client: Client) -> MailboxResponse:
    """Forget the client id, secret and sign-in."""
    return MailboxResponse.of(
        await client.mailbox.disconnect(client.tenant_id, administrator=client.actor.administrator)
    )


@router.get("/send", **SEE_SENDING)
async def get_send_overview(client: Client) -> SendOverviewResponse:
    return SendOverviewResponse.of(await client.sender.overview(client.tenant_id))


class TestSendBody(BaseModel):
    # Which email to test. None tests the default.
    template_id: UUID | None = None


class RunBody(BaseModel):
    """Who gets a first email now. Nothing chosen means every lead waiting, each with
    their own email, their group's, or the default."""

    group_id: UUID | None = None
    lead_ids: list[UUID] | None = Field(default=None, max_length=2000)
    # Send this email to all of them instead.
    template_id: UUID | None = None


@router.post("/send/test", **CHANGE_EMAILS)
async def send_test_email(client: Client, body: TestSendBody | None = None) -> TestSendResponse:
    """Send an email to the test address, to see how it looks. Contacts nobody."""
    chosen = body.template_id if body else None
    return TestSendResponse(
        to_address=(await client.sender.send_test(client.tenant_id, template_id=chosen)).to_address
    )


@router.post("/send", **CHANGE_SENDING)
async def send_to_leads(client: Client, body: RunBody | None = None) -> RunResponse:
    """Send what is due, up to today's limit. With a group or leads chosen, only first
    emails to those leads. In test mode it sends up to three samples to the test
    address and contacts nobody."""
    chosen = body or RunBody()
    result = await client.sender.run(
        client.tenant_id,
        administrator=client.actor.administrator,
        group_id=chosen.group_id,
        lead_ids=chosen.lead_ids,
        template_id=chosen.template_id,
        by=client.actor.user_id,
    )
    return RunResponse.of(result, await client.sender.overview(client.tenant_id))


@router.post("/send/start", **CHANGE_SENDING)
async def start_sending(client: Client) -> SendOverviewResponse:
    """Let Sam send by itself, inside the sending hours and under the daily limit."""
    await client.sender.start(
        client.tenant_id, administrator=client.actor.administrator, by=client.actor.user_id
    )
    return SendOverviewResponse.of(await client.sender.overview(client.tenant_id))


@router.post("/send/pause", **CHANGE_SENDING)
async def pause_sending(client: Client) -> SendOverviewResponse:
    """Stop sending by itself. Settings, leads and history are kept."""
    await client.sender.pause(
        client.tenant_id, administrator=client.actor.administrator, by=client.actor.user_id
    )
    return SendOverviewResponse.of(await client.sender.overview(client.tenant_id))


# Public: Google's return

_NO_CACHE = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex",
}


def _back(runtime: OutreachRuntime, **query: str) -> RedirectResponse:
    base = runtime.web_base_url.rstrip("/")
    return RedirectResponse(
        f"{base}/app/sam?{urlencode(query)}", status_code=303, headers=_NO_CACHE
    )


@public_router.get("/google/callback")
async def google_callback(
    runtime: Annotated[OutreachRuntime, Depends(get_outreach_runtime)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    code: str = "",
    state: str = "",
    error: str = "",
) -> RedirectResponse:
    """Where Google sends the person after they approve or refuse. It finishes the
    connection and sends them back to Sam. Who it is for comes from `state`, which we
    signed, and which works once."""
    if runtime.secrets is None:
        return _back(runtime, mailbox="error", message="Mailbox connections are not switched on.")
    parsed = parse_state(runtime.secrets, state, now=utcnow())
    if parsed is None:
        return _back(
            runtime, mailbox="error", message="This sign-in link has expired. Start again."
        )
    message = ""
    address = ""
    async with tenant_session(settings, parsed.tenant_id) as session:
        directory = SqlMailboxDirectory(session)
        desk = MailboxDesk(
            mailboxes=SqlMailboxStore(session),
            google=runtime.google,
            secrets=runtime.secrets,
            api_public_url=runtime.api_public_url,
            directory=directory,
        )
        try:
            if error or not code:
                # Whatever happens, the link is used up. Say so and let them start again.
                extra = mailbox_in(parsed.nonce)
                store = SqlMailboxStore(session) if extra is None else directory.store(extra)
                await store.clear_pending(parsed.tenant_id)
                message = "Google sign-in was cancelled."
            else:
                address = await desk.finish(state, code)
        except ValidationError as failure:
            # Caught here so the work above is kept: the link must be used up.
            message = failure.message
    if message:
        return _back(runtime, mailbox="error", message=message)
    return _back(runtime, mailbox="connected", address=address)


@public_router.get("/microsoft/callback")
async def microsoft_callback(
    runtime: Annotated[OutreachRuntime, Depends(get_outreach_runtime)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    code: str = "",
    state: str = "",
    error: str = "",
    error_description: str = "",
    admin_consent: str = "",
) -> RedirectResponse:
    """Where Microsoft sends the person after they sign in, refuse, or (for IT) approve
    the app for their organization. Who it is for comes from `state`, which we signed."""
    if runtime.secrets is None:
        return _back(runtime, mailbox="error", message="Mailbox connections are not switched on.")
    now = utcnow()
    if admin_consent or parse_state(runtime.secrets, state, now=now, purpose=ADMIN_PURPOSE):
        if parse_state(runtime.secrets, state, now=now, purpose=ADMIN_PURPOSE) is None:
            return _back(runtime, mailbox="error", message="This approval link has expired.")
        if error or admin_consent.lower() != "true":
            return _back(
                runtime,
                mailbox="error",
                message="The app was not approved. Your IT administrator can try the link again.",
            )
        return _back(runtime, mailbox="admin_approved")
    parsed = parse_state(runtime.secrets, state, now=now, purpose=MICROSOFT_PURPOSE)
    if parsed is None:
        return _back(
            runtime, mailbox="error", message="This sign-in link has expired. Start again."
        )
    async with tenant_session(settings, parsed.tenant_id) as session:
        desk = MailboxDesk(
            mailboxes=SqlMailboxStore(session),
            google=runtime.google,
            microsoft=runtime.microsoft,
            secrets=runtime.secrets,
            api_public_url=runtime.api_public_url,
            directory=SqlMailboxDirectory(session),
        )
        try:
            if error or not code:
                # Whatever happens, the link is used up.
                refusal = await desk.refused_microsoft(state, error, error_description)
                outcome = "admin_consent" if admin_consent_needed(refusal) else "error"
                result = {"mailbox": outcome, "message": str(refusal)}
            else:
                connected = await desk.finish_microsoft(state, code)
                result = {
                    "mailbox": "connected" if connected.state == "connected" else "needs_it_setup",
                    "address": connected.address,
                    "provider": "microsoft",
                }
                if connected.message:
                    result["message"] = connected.message
        except ValidationError as failure:
            # Caught here so the work above is kept: the link must be used up.
            result = {"mailbox": "error", "message": failure.message}
    return _back(runtime, **result)


# Public: unsubscribe

_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>{title}</title>
<style>
body{{margin:0;background:#f3f2f1;color:#201f1e;font:16px/1.5 "Segoe UI",system-ui,sans-serif}}
main{{max-width:30rem;margin:12vh auto;padding:32px;background:#fff;border-radius:4px;
box-shadow:0 1.6px 3.6px rgb(0 0 0/.13)}}
h1{{margin:0 0 12px;font-size:1.4rem}}p{{margin:0 0 20px;color:#605e5c}}
button{{min-height:44px;padding:0 24px;border:0;border-radius:2px;background:#593196;
color:#fff;font:600 1rem "Segoe UI",system-ui,sans-serif;cursor:pointer}}
</style></head><body><main>{body}</main></body></html>"""

_HEADERS = {
    **_NO_CACHE,
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'",
}


def _html(title: str, body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(
        _PAGE.format(title=escape(title), body=body), status_code=status, headers=_HEADERS
    )


def _bad_link() -> HTMLResponse:
    return _html(
        "Link not recognized",
        "<h1>This link doesn't work</h1><p>It may be incomplete. If you keep getting emails "
        "you don't want, reply to one and ask to be removed.</p>",
        404,
    )


def _who(business: str) -> str:
    return escape(business) if business else "this sender"


@public_router.get("/unsubscribe/{token}")
async def unsubscribe_page(
    token: str,
    runtime: Annotated[OutreachRuntime, Depends(get_outreach_runtime)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> Response:
    """Shows what will happen and asks for a click. Opening the link changes nothing, so
    a mail scanner that fetches it cannot unsubscribe anyone."""
    named = None if runtime.secrets is None else parse_token(runtime.secrets, token)
    if named is None:
        return _bad_link()
    tenant_id, lead_id = named
    async with tenant_session(settings, tenant_id) as session:
        found = await UnsubscribeDesk(
            agents=SqlAgentStore(session), leads=SqlLeadStore(session)
        ).lookup(tenant_id, lead_id)
    if found is None:
        return _bad_link()
    if found.already_stopped:
        return _html(
            "Unsubscribed",
            f"<h1>You're not on the list</h1><p>{_who(found.business_name)} is not sending "
            f"emails to {escape(found.masked_address)}.</p>",
        )
    return _html(
        "Unsubscribe",
        f"<h1>Stop emails from {_who(found.business_name)}?</h1>"
        f"<p>We'll stop sending to {escape(found.masked_address)}.</p>"
        f'<form method="post"><button type="submit">Unsubscribe</button></form>',
    )


@public_router.post("/unsubscribe/{token}")
async def unsubscribe(
    token: str,
    runtime: Annotated[OutreachRuntime, Depends(get_outreach_runtime)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> Response:
    """Stops emails to this lead for good. A mail app's one-click unsubscribe button posts
    here too. Doing it twice is harmless."""
    named = None if runtime.secrets is None else parse_token(runtime.secrets, token)
    if named is None:
        return _bad_link()
    tenant_id, lead_id = named
    async with tenant_session(settings, tenant_id) as session:
        desk = UnsubscribeDesk(agents=SqlAgentStore(session), leads=SqlLeadStore(session))
        found = await desk.lookup(tenant_id, lead_id)
        done = await desk.confirm(tenant_id, lead_id)
    if not done or found is None:
        return _bad_link()
    return _html(
        "Unsubscribed",
        f"<h1>You're unsubscribed</h1><p>{_who(found.business_name)} won't email "
        f"{escape(found.masked_address)} again.</p>",
    )
