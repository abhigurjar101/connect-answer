"""Connecting Sam to a customer's Google mailbox: what is stored, who may do it, and that
a sign-in link works once, for one organization."""

from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest

from connect.integrations.ports import MailboxAuthError
from connect.modules.outreach.application.mailbox import (
    make_state,
    parse_state,
    redirect_uri,
)
from connect.modules.outreach.domain.mailbox import clean_client_id, clean_client_secret
from connect.modules.outreach.tests.fakes import (
    API,
    CLIENT_ID,
    CLIENT_SECRET,
    NOW,
    OTHER,
    OWNER,
    TENANT,
    World,
    state_of,
)
from connect.platform.common.errors import (
    ConflictError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.security.secrets import SecretBox, generate_key


async def _save(world: World) -> None:
    await world.mailbox.save_app(
        TENANT, administrator=True, client_id=CLIENT_ID, client_secret=CLIENT_SECRET
    )


async def test_nothing_is_connected_at_first_and_the_redirect_address_is_ours() -> None:
    status = await World().mailbox.status(TENANT)
    assert (status.state, status.client_id, status.address) == ("none", "", "")
    assert status.redirect_uri == f"{API}/api/v1/outreach/google/callback"
    assert status.available is True
    assert redirect_uri(f"{API}/") == status.redirect_uri


async def test_the_client_secret_is_stored_encrypted_and_never_shown() -> None:
    world = World()
    await _save(world)
    stored = world.mailboxes.rows[TENANT]
    assert CLIENT_SECRET not in stored.client_secret_sealed
    assert world.secrets.decrypt(stored.client_secret_sealed) == CLIENT_SECRET
    status = await world.mailbox.status(TENANT)
    assert (status.state, status.client_id) == ("app_saved", CLIENT_ID)
    assert CLIENT_SECRET not in repr(status)


@pytest.mark.parametrize(
    "client_id",
    ["", "not-a-client-id", "123-abc.example.com", "x" * 250 + ".apps.googleusercontent.com"],
)
def test_a_client_id_must_look_like_googles(client_id: str) -> None:
    with pytest.raises(ValidationError, match="client ID"):
        clean_client_id(client_id)


@pytest.mark.parametrize("secret", ["", "short", "has a space in it", "x" * 250])
def test_a_client_secret_must_look_like_googles(secret: str) -> None:
    with pytest.raises(ValidationError, match="client secret"):
        clean_client_secret(secret)


async def test_only_an_administrator_changes_the_mailbox() -> None:
    world = World()
    with pytest.raises(PermissionDeniedError):
        await world.mailbox.save_app(
            TENANT, administrator=False, client_id=CLIENT_ID, client_secret=CLIENT_SECRET
        )
    await _save(world)
    with pytest.raises(PermissionDeniedError):
        await world.mailbox.start(TENANT, administrator=False, user_id=uuid4())
    with pytest.raises(PermissionDeniedError):
        await world.mailbox.disconnect(TENANT, administrator=False)
    assert (await world.mailbox.status(TENANT)).state == "app_saved"


async def test_without_a_secret_key_nothing_can_be_stored() -> None:
    world = World()
    off = type(world.mailbox)(
        mailboxes=world.mailboxes,
        google=world.google,
        secrets=None,
        api_public_url=API,
    )
    assert (await off.status(TENANT)).available is False
    with pytest.raises(ServiceUnavailableError, match="not switched on"):
        await off.save_app(
            TENANT, administrator=True, client_id=CLIENT_ID, client_secret=CLIENT_SECRET
        )
    assert world.mailboxes.rows == {}


async def test_the_whole_sign_in_connects_the_mailbox() -> None:
    world = World()
    address = await world.connect_mailbox()
    assert address == "pat@mailbox.example.test"
    status = await world.mailbox.status(TENANT)
    assert (status.state, status.address) == ("connected", address)
    # Google got the real secret, decrypted only for the call.
    assert world.google.connects == [
        {"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET, "code": "the-code"}
    ]
    stored = world.mailboxes.rows[TENANT]
    assert "1//refresh" not in stored.refresh_token_sealed
    assert world.secrets.decrypt(stored.refresh_token_sealed) == "1//refresh"
    assert stored.pending_hash == "" and stored.pending_expires is None


async def test_a_sign_in_link_needs_the_client_to_be_saved_first() -> None:
    with pytest.raises(ConflictError, match="client ID and secret first"):
        await World().mailbox.start(TENANT, administrator=True, user_id=uuid4())


async def test_a_sign_in_link_works_once() -> None:
    world = World()
    await _save(world)
    url = await world.mailbox.start(TENANT, administrator=True, user_id=OWNER.user_id)
    await world.mailbox.finish(state_of(url), "code-1")
    with pytest.raises(ValidationError, match="already used"):
        await world.mailbox.finish(state_of(url), "code-2")
    assert len(world.google.connects) == 1


async def test_a_newer_link_replaces_an_older_one() -> None:
    world = World()
    await _save(world)
    old = await world.mailbox.start(TENANT, administrator=True, user_id=OWNER.user_id)
    new = await world.mailbox.start(TENANT, administrator=True, user_id=OWNER.user_id)
    with pytest.raises(ValidationError):
        await world.mailbox.finish(state_of(old), "code")
    assert await world.mailbox.finish(state_of(new), "code")


async def test_an_expired_or_altered_link_is_refused() -> None:
    world = World()
    await _save(world)
    url = await world.mailbox.start(TENANT, administrator=True, user_id=OWNER.user_id)
    state = state_of(url)
    world.advance(minutes=16)
    with pytest.raises(ValidationError, match="expired"):
        await world.mailbox.finish(state, "code")
    assert world.google.connects == []

    world.advance(minutes=-16)
    fresh = state_of(await world.mailbox.start(TENANT, administrator=True, user_id=OWNER.user_id))
    forged = fresh.replace(TENANT.hex, OTHER.hex, 1)
    with pytest.raises(ValidationError):
        await world.mailbox.finish(forged, "code")
    with pytest.raises(ValidationError):
        await world.mailbox.finish("garbage", "code")


def test_a_state_is_for_one_organization_and_one_person() -> None:
    secrets = SecretBox(generate_key())
    expires = NOW + timedelta(minutes=10)
    user = uuid4()
    state = make_state(secrets, tenant_id=TENANT, user_id=user, expires_at=expires, nonce="n1")
    parsed = parse_state(secrets, state, now=NOW)
    assert parsed is not None
    assert (parsed.tenant_id, parsed.user_id, parsed.nonce) == (TENANT, user, "n1")
    assert parse_state(SecretBox(generate_key()), state, now=NOW) is None
    assert parse_state(secrets, state, now=NOW + timedelta(minutes=11)) is None
    assert parse_state(secrets, state[:-3] + "AAA", now=NOW) is None
    assert parse_state(secrets, "a.b.c.d.e", now=NOW) is None


async def test_a_refusal_from_google_explains_why_and_leaves_the_mailbox_unconnected() -> None:
    world = World()
    await _save(world)
    world.google.connect_error = MailboxAuthError("Google did not accept the client secret.")
    url = await world.mailbox.start(TENANT, administrator=True, user_id=OWNER.user_id)
    with pytest.raises(ValidationError, match="client secret"):
        await world.mailbox.finish(state_of(url), "code")
    status = await world.mailbox.status(TENANT)
    assert (status.state, status.address) == ("app_saved", "")
    # The link is used up even though it failed.
    assert world.mailboxes.rows[TENANT].pending_hash == ""


async def test_a_secret_that_cannot_be_opened_asks_for_it_again() -> None:
    world = World()
    await _save(world)
    url = await world.mailbox.start(TENANT, administrator=True, user_id=OWNER.user_id)
    # The stored secret was sealed under a key this server no longer has.
    stored = world.mailboxes.rows[TENANT]
    world.mailboxes.rows[TENANT] = replace(
        stored, client_secret_sealed=SecretBox(generate_key()).encrypt("old")
    )
    with pytest.raises(ValidationError, match="could not be read"):
        await world.mailbox.finish(state_of(url), "code")
    assert world.google.connects == []


async def test_saving_a_new_client_signs_the_mailbox_out_and_disconnect_forgets_everything() -> (
    None
):
    world = World()
    await world.connect_mailbox()
    await world.mailbox.save_app(
        TENANT,
        administrator=True,
        client_id="999-new.apps.googleusercontent.com",
        client_secret="GOCSPX-another-secret",
    )
    stored = world.mailboxes.rows[TENANT]
    assert (stored.state, stored.address, stored.refresh_token_sealed) == ("app_saved", "", "")
    assert (await world.mailbox.disconnect(TENANT, administrator=True)).state == "none"
    assert world.mailboxes.rows == {}


async def test_one_organization_cannot_see_anothers_mailbox() -> None:
    world = World()
    await world.connect_mailbox()
    assert (await world.mailbox.status(OTHER)).state == "none"
