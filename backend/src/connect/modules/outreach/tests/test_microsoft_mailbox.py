# pyright: reportPrivateUsage=false
"""Sam with a Microsoft 365 or Outlook mailbox: connecting with PKCE, a shared mailbox and
its "Send As" check, IT approval, sending, replies, rotated tokens and the lower limit for
personal accounts."""

import base64
import hashlib
from dataclasses import replace

import pytest

from connect.integrations.ports import (
    AdminConsentNeeded,
    InboxMessage,
    MailboxAuthError,
    SendAsDenied,
)
from connect.modules.outreach.application.mailbox import Connected
from connect.modules.outreach.tests.fakes import MEMBER, OWNER, TENANT, World, state_of
from connect.modules.outreach.tests.test_sending import _ready, _settings
from connect.platform.common.errors import (
    ConflictError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)

PERSON = "pat@contoso.example.test"
SHARED = "sam@contoso.example.test"


def _start(world: World, **options: object) -> str:
    values: dict[str, object] = {"mailbox_type": "own"}
    values.update(options)
    return world.mailbox.start_microsoft(
        TENANT,
        administrator=True,
        user_id=OWNER.user_id,
        **values,  # type: ignore[arg-type]
    )


def _connect(world: World, **options: object) -> Connected:
    return world.mailbox.finish_microsoft(state_of(_start(world, **options)), "the-code")


def _ready_microsoft(world: World, *, leads: int = 3, **options: object) -> None:
    """Sam set up with an email and leads, sending from Microsoft."""
    _ready(world, leads=leads)
    world.mailbox.disconnect(TENANT, administrator=True)
    _connect(world, **options)


# Connecting


def test_connecting_a_microsoft_mailbox_uses_pkce_and_needs_nothing_typed_in() -> None:
    world = World()
    world.hired()
    connected = _connect(world)
    assert connected == Connected(address=PERSON, state="connected")
    status = world.mailbox.status(TENANT)
    assert (status.provider, status.state, status.address) == ("microsoft", "connected", PERSON)
    assert status.can_read and status.microsoft_available and status.client_id == ""
    assert status.connected_user == "" and status.daily_cap_limit is None
    # The challenge in the link is the S256 of the verifier used at the exchange.
    verifier = str(world.microsoft.connects[0]["verifier"])
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    assert world.microsoft.consents[0]["challenge"] == digest.decode()
    assert 43 <= len(verifier) <= 128
    stored = world.mailboxes.get(TENANT)
    assert stored is not None and world.secrets.decrypt(stored.refresh_token_sealed) == "ms-refresh"


def test_a_sign_in_link_works_once() -> None:
    world = World()
    world.hired()
    state = state_of(_start(world))
    world.mailbox.finish_microsoft(state, "the-code")
    with pytest.raises(ValidationError, match="already used"):
        world.mailbox.finish_microsoft(state, "again")
    with pytest.raises(ValidationError, match="expired"):
        world.mailbox.finish_microsoft("made.up.state.value.sig", "code")
    # A Google link is not a Microsoft one.
    assert len(world.microsoft.connects) == 1


def test_an_expired_link_is_refused() -> None:
    world = World()
    world.hired()
    state = state_of(_start(world))
    world.advance(minutes=16)
    with pytest.raises(ValidationError, match="expired"):
        world.mailbox.finish_microsoft(state, "the-code")


def test_reading_replies_can_be_left_off() -> None:
    world = World()
    world.hired()
    _connect(world, read_replies=False)
    assert world.microsoft.consents[0]["read"] is False
    # Even if Microsoft granted it anyway, Sam does not read what was not asked for.
    assert not world.mailbox.status(TENANT).can_read


def test_only_an_administrator_connects_and_only_when_microsoft_is_switched_on() -> None:
    world = World()
    world.hired()
    with pytest.raises(PermissionDeniedError):
        world.mailbox.start_microsoft(
            TENANT, administrator=MEMBER.administrator, user_id=MEMBER.user_id, mailbox_type="own"
        )
    world.microsoft.configured = False
    assert not world.mailbox.status(TENANT).microsoft_available
    with pytest.raises(ServiceUnavailableError, match="not switched on"):
        _start(world)


def test_one_provider_at_a_time() -> None:
    world = World()
    world.hired()
    world.connect_mailbox()
    with pytest.raises(ConflictError, match="Disconnect the Google mailbox first"):
        _start(world)
    world.mailbox.disconnect(TENANT, administrator=True)
    _connect(world)
    with pytest.raises(ConflictError, match="Disconnect the Microsoft mailbox first"):
        world.connect_mailbox()
    assert world.mailbox.status(TENANT).provider == "microsoft"


def test_a_saved_but_unused_google_client_is_replaced_by_microsoft() -> None:
    world = World()
    world.hired()
    from connect.modules.outreach.tests.fakes import CLIENT_ID, CLIENT_SECRET

    world.mailbox.save_app(
        TENANT, administrator=True, client_id=CLIENT_ID, client_secret=CLIENT_SECRET
    )
    _connect(world)
    status = world.mailbox.status(TENANT)
    assert status.provider == "microsoft" and status.client_id == ""


def test_signing_in_again_keeps_the_mailbox_working_until_it_finishes() -> None:
    world = World()
    world.hired()
    _connect(world)
    url = _start(world)
    assert world.microsoft.consents[-1]["again"] is True
    status = world.mailbox.status(TENANT)
    assert status.state == "connected" and status.address == PERSON
    world.mailbox.finish_microsoft(state_of(url), "new-code")
    assert world.mailbox.status(TENANT).state == "connected"


def test_a_refused_sign_in_is_explained_and_uses_up_the_link() -> None:
    world = World()
    world.hired()
    state = state_of(_start(world))
    refusal = world.mailbox.refused_microsoft(state, "access_denied", "AADSTS65001: no consent")
    assert isinstance(refusal, AdminConsentNeeded)
    with pytest.raises(ValidationError):
        world.mailbox.finish_microsoft(state, "late")
    plain = world.mailbox.refused_microsoft(state_of(_start(world)), "access_denied", "")
    assert not isinstance(plain, AdminConsentNeeded)


def test_a_failed_exchange_is_a_sentence_for_the_customer() -> None:
    world = World()
    world.hired()
    world.microsoft.connect_error = MailboxAuthError("Sending email was not approved.")
    with pytest.raises(ValidationError, match="Sending email was not approved"):
        _connect(world)
    assert world.mailbox.status(TENANT).state == "app_saved"


def test_it_gets_an_approval_link_and_a_ready_email() -> None:
    world = World()
    world.hired()
    consent = world.mailbox.admin_consent(TENANT, administrator=True, user_id=OWNER.user_id)
    assert consent.url in consent.body and "approve" in consent.subject.lower()
    assert "delegated" in consent.body.lower()
    assert world.mailbox.admin_returned(state_of(consent.url))
    # IT may take weeks, not minutes.
    world.advance(days=20)
    assert world.mailbox.admin_returned(state_of(consent.url))
    # A sign-in link is not an approval link.
    assert not world.mailbox.admin_returned(state_of(_start(world)))
    with pytest.raises(PermissionDeniedError):
        world.mailbox.admin_consent(TENANT, administrator=False, user_id=MEMBER.user_id)


# A shared mailbox


def test_a_shared_mailbox_is_checked_by_sending_as_it_once() -> None:
    world = World()
    world.hired()
    connected = _connect(world, mailbox_type="shared", shared_address=" Sam@Contoso.Example.Test ")
    assert connected.state == "connected" and connected.address == SHARED
    assert world.microsoft.consents[0]["shared"] is True
    assert world.microsoft.connects[0]["shared"] is True
    [(probe, mailbox)] = world.microsoft.sent
    assert mailbox == SHARED and f"To: {PERSON}" in probe.decode()
    status = world.mailbox.status(TENANT)
    assert (status.address, status.connected_user, status.mailbox_type) == (
        SHARED,
        PERSON,
        "shared",
    )


def test_a_shared_mailbox_without_send_as_waits_for_it() -> None:
    world = World()
    _ready(world)
    world.mailbox.disconnect(TENANT, administrator=True)
    world.microsoft.send_errors = [SendAsDenied('Ask IT for "Send As".')]
    connected = _connect(world, mailbox_type="shared", shared_address=SHARED)
    assert connected.state == "needs_it_setup" and "Send As" in connected.message
    blockers = world.sender.overview(TENANT).blockers
    assert any("Send As" in item and SHARED in item for item in blockers)
    world.microsoft.send_errors = [SendAsDenied("still no")]
    with pytest.raises(ConflictError, match="still no"):
        world.mailbox.check_shared(TENANT, administrator=True)
    assert world.mailbox.status(TENANT).state == "needs_it_setup"
    status = world.mailbox.check_shared(TENANT, administrator=True)
    assert status.state == "connected"
    assert world.sender.overview(TENANT).blockers == ()


def test_a_shared_mailbox_needs_a_real_address_and_a_work_account() -> None:
    world = World()
    world.hired()
    with pytest.raises(ValidationError, match="shared mailbox"):
        _start(world, mailbox_type="shared", shared_address="not an address")
    world.microsoft.connection = replace(world.microsoft.connection, personal=True)
    with pytest.raises(ValidationError, match="personal"):
        _connect(world, mailbox_type="shared", shared_address=SHARED)


def test_a_mailbox_not_found_is_explained_at_connect() -> None:
    world = World()
    world.hired()
    world.microsoft.send_errors = [MailboxAuthError("Microsoft could not find that mailbox.")]
    with pytest.raises(ValidationError, match="could not find"):
        _connect(world, mailbox_type="shared", shared_address=SHARED)


# Sending and replies


def test_sam_sends_through_microsoft() -> None:
    world = World()
    _ready_microsoft(world)
    result = world.sender.run(TENANT, administrator=True)
    assert result.sent == 3 and world.google.sent == []
    assert [mailbox for _, mailbox in world.microsoft.sent] == ["", "", ""]
    sends = sorted(world.sends.rows.values(), key=lambda item: item.to_address)
    assert sends[0].provider_message_id.startswith("<ms-")
    assert sends[0].thread_id == sends[0].provider_message_id


def test_a_shared_mailbox_sends_as_itself() -> None:
    world = World()
    _ready_microsoft(world, leads=1, mailbox_type="shared", shared_address=SHARED)
    world.sender.run(TENANT, administrator=True)
    raw, mailbox = world.microsoft.sent[-1]
    assert mailbox == SHARED and f"From: Pat Example <{SHARED}>" in raw.decode()


def test_a_new_refresh_token_from_microsoft_is_saved() -> None:
    world = World()
    _ready_microsoft(world, leads=2)
    world.microsoft.rotate_to = "ms-refresh-2"
    world.sender.run(TENANT, administrator=True)
    stored = world.mailboxes.get(TENANT)
    assert stored is not None
    assert world.secrets.decrypt(stored.refresh_token_sealed) == "ms-refresh-2"
    assert world.microsoft.tokens_used == ["ms-refresh", "ms-refresh-2"]


def test_losing_send_as_mid_run_stops_and_asks_for_it() -> None:
    world = World()
    _ready_microsoft(world, mailbox_type="shared", shared_address=SHARED)
    world.microsoft.send_errors = [SendAsDenied('Ask IT for "Send As".')]
    result = world.sender.run(TENANT, administrator=True)
    assert result.sent == 0 and "Send As" in result.stopped
    assert world.mailbox.status(TENANT).state == "needs_it_setup"


def test_a_revoked_sign_in_says_microsoft() -> None:
    world = World()
    _ready_microsoft(world)
    world.microsoft.send_errors = [MailboxAuthError("Connect your Microsoft mailbox again.")]
    world.sender.run(TENANT, administrator=True)
    assert world.mailbox.status(TENANT).state == "needs_reconnect"
    blockers = world.sender.overview(TENANT).blockers
    assert any(item.startswith("Microsoft stopped accepting") for item in blockers)


def test_a_personal_outlook_account_sends_at_most_a_hundred_a_day() -> None:
    world = World()
    world.microsoft.connection = replace(
        world.microsoft.connection, personal=True, signed_in="pat@outlook.com"
    )
    _ready(world, leads=1)
    world.desk.update_settings(OWNER, TENANT, _settings(daily_cap=150))
    world.mailbox.disconnect(TENANT, administrator=True)
    _connect(world)
    assert world.mailbox.status(TENANT).daily_cap_limit == 100
    overview = world.sender.overview(TENANT)
    assert overview.daily_cap == 100 and overview.remaining_today == 100


def test_replies_are_read_from_microsoft_and_matched() -> None:
    world = World()
    _ready_microsoft(world, leads=1)
    world.sender.run(TENANT, administrator=True)
    world.advance(minutes=30)
    [sent] = list(world.sends.rows.values())
    lead = next(iter(world.leads.rows.values()))
    world.microsoft.inbox.append(
        InboxMessage(
            message_id="<reply@example.com>",
            thread_id=sent.thread_id,
            from_address=lead.email,
            subject="Re: Quick question",
            snippet="Yes, let's talk Tuesday",
            received_at=world.now,
            automatic=False,
        )
    )
    # Sam's own address is never a reply.
    world.microsoft.inbox.append(
        InboxMessage(
            message_id="<own@x>",
            thread_id=sent.thread_id,
            from_address=PERSON,
            subject="Re: Quick question",
            snippet="note to self",
            received_at=world.now,
            automatic=False,
        )
    )
    result = world.reader.check(TENANT)
    assert (result.found, result.hot) == (1, 1)
    assert world.leads.rows[lead.id].status == "replied"


def test_the_summary_goes_to_the_person_not_the_shared_mailbox() -> None:
    world = World()
    _ready_microsoft(world, leads=1, mailbox_type="shared", shared_address=SHARED)
    assert world.summary.send(TENANT, only_if_due=False)
    raw, mailbox = world.microsoft.sent[-1]
    assert mailbox == SHARED and f"To: {PERSON}" in raw.decode()


def test_a_test_email_does_not_wait_for_a_test_address() -> None:
    world = World()
    _ready_microsoft(world, leads=1)
    # Settings never saved: test mode on (the default) and no test address yet.
    agent = world.agents.rows[TENANT]
    world.agents.rows[TENANT] = replace(
        agent, settings=replace(agent.settings, test_mode=True, test_address="")
    )
    overview = world.sender.overview(TENANT)
    assert any("test emails go to" in item for item in overview.blockers)
    assert overview.test_blockers == ()
    assert world.sender.send_test(TENANT).to_address == PERSON
