"""Onboarding checklist, organization profile, branches, go-live, members, and invitations."""

from datetime import date, timedelta
from uuid import uuid4

import pytest

from connect.modules.tenants.application.setup import Actor, BranchInput, ProfileInput
from connect.modules.tenants.domain.invitation import (
    INVITATION_LIFETIME,
    Invitation,
    hash_invitation_token,
    new_invitation_token,
)
from connect.modules.tenants.domain.organization import (
    Address,
    clean_address,
    clean_npi,
    clean_tax_id,
)
from connect.modules.tenants.infrastructure.handlers import invitation_email
from connect.modules.tenants.tests.setup_fakes import NOW, SetupWorld
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.messaging.contracts import GO_LIVE_REQUESTED, INVITATION_REQUESTED

ADDRESS = Address(line1="100 Main St", city="Fairfax", state="va", postal_code="22030")
# 1234567893 is the sample NPI CMS publishes for check-digit testing.
VALID_NPI = "1234567893"
PROFILE = ProfileInput(
    legal_name="Example Clinic LLC",
    tax_id="12 3456789",
    npi=VALID_NPI,
    address=ADDRESS,
    go_live_date=date(2027, 1, 15),
)
BRANCH = BranchInput(name="Main Office", address=ADDRESS, phone="(703) 555-0142", npi="")


async def _statuses(world: SetupWorld) -> dict[str, str]:
    _tenant, checklist = await world.setup.checklist(await world.actor(), world.tenant_id)
    return {item.key: item.status for item in checklist.sections}


async def test_a_new_medical_tenant_starts_with_nothing_done() -> None:
    world = SetupWorld()
    tenant, checklist = await world.setup.checklist(await world.actor(), world.tenant_id)
    assert tenant.code == "CA-7KQ2M9XA"
    assert await _statuses(world) == {
        "organization_profile": "pending",
        "branches": "pending",
        "users": "pending",
        "branding": "coming_soon",
        "communication": "coming_soon",
        "compliance": "coming_soon",
    }
    assert (checklist.completed, checklist.total, checklist.percent) == (0, 3, 0)
    assert checklist.can_request_go_live is False


async def test_a_business_has_no_compliance_section_and_may_skip_branches() -> None:
    world = SetupWorld(organization_type="business")
    _tenant, checklist = await world.setup.checklist(await world.actor(), world.tenant_id)
    sections = {item.key: item for item in checklist.sections}
    assert "compliance" not in sections
    assert "NPI" not in sections["organization_profile"].description
    assert sections["branches"].required is False
    assert sections["branches"].skippable is True

    await world.setup.skip(await world.actor(), world.tenant_id, "branches")
    await world.setup.skip(await world.actor(), world.tenant_id, "users")
    assert (await _statuses(world))["branches"] == "skipped"
    _tenant, checklist = await world.setup.checklist(await world.actor(), world.tenant_id)
    assert (checklist.completed, checklist.total, checklist.percent) == (2, 3, 67)


async def test_a_medical_tenant_cannot_skip_branches_and_nobody_skips_the_profile() -> None:
    world = SetupWorld()
    with pytest.raises(ConflictError):
        await world.setup.skip(await world.actor(), world.tenant_id, "branches")
    with pytest.raises(ValidationError):
        await world.setup.skip(await world.actor(), world.tenant_id, "organization_profile")


async def test_a_business_is_not_asked_for_a_tax_id_or_npi() -> None:
    world = SetupWorld(organization_type="business")
    no_ids = ProfileInput(
        legal_name=PROFILE.legal_name, tax_id="", npi="", address=ADDRESS, go_live_date=None
    )
    saved = await world.setup.save_profile(await world.actor(), world.tenant_id, no_ids)
    assert saved.medical is False
    assert saved.is_complete
    assert (await _statuses(world))["organization_profile"] == "completed"
    # One sent anyway, by an old page say, is not kept.
    kept = await world.setup.save_profile(await world.actor(), world.tenant_id, PROFILE)
    assert (kept.tax_id, kept.npi) == ("", "")


async def test_a_medical_organization_still_needs_its_tax_id() -> None:
    world = SetupWorld()
    no_tax_id = ProfileInput(
        legal_name=PROFILE.legal_name, tax_id="", npi="", address=ADDRESS, go_live_date=None
    )
    saved = await world.setup.save_profile(await world.actor(), world.tenant_id, no_tax_id)
    assert saved.is_complete is False
    assert (await _statuses(world))["organization_profile"] == "pending"


async def test_saving_the_profile_cleans_it_and_completes_the_section() -> None:
    world = SetupWorld()
    saved = await world.setup.save_profile(await world.actor(), world.tenant_id, PROFILE)
    assert saved.tax_id == "12-3456789"
    assert saved.address.state == "VA"
    assert saved.is_complete
    assert world.profiles.saved_by[world.tenant_id] == world.owner_id
    assert (await _statuses(world))["organization_profile"] == "completed"


async def test_a_partial_profile_is_saved_as_a_draft() -> None:
    world = SetupWorld()
    draft = ProfileInput(
        legal_name="Example Clinic LLC", tax_id="", npi="", address=Address(), go_live_date=None
    )
    saved = await world.setup.save_profile(await world.actor(), world.tenant_id, draft)
    assert saved.legal_name == "Example Clinic LLC"
    assert saved.is_complete is False
    assert (await _statuses(world))["organization_profile"] == "pending"
    assert (
        await world.setup.profile(await world.actor(), world.tenant_id)
    ).legal_name == "Example Clinic LLC"


@pytest.mark.parametrize(
    "change",
    [
        {"tax_id": "12345"},
        {"npi": "1234567890"},
        {"npi": "12345"},
        {"address": Address(line1="1 Main", city="X", state="Virginia", postal_code="22030")},
        {"address": Address(line1="1 Main", city="X", state="VA", postal_code="2203")},
        {"go_live_date": NOW.date() - timedelta(days=1)},
    ],
)
async def test_a_filled_field_must_be_valid(change: dict[str, object]) -> None:
    world = SetupWorld()
    values = {
        "legal_name": PROFILE.legal_name,
        "tax_id": PROFILE.tax_id,
        "npi": PROFILE.npi,
        "address": PROFILE.address,
        "go_live_date": PROFILE.go_live_date,
        **change,
    }
    with pytest.raises(ValidationError):
        await world.setup.save_profile(
            await world.actor(),
            world.tenant_id,
            ProfileInput(**values),  # pyright: ignore[reportArgumentType]
        )
    assert world.profiles.rows == {}


def test_identifier_formats() -> None:
    assert clean_tax_id("12-3456789") == "12-3456789"
    assert clean_tax_id("") == ""
    assert clean_npi(" 1234567893 ") == VALID_NPI
    assert clean_npi("") == ""
    assert clean_address(Address(postal_code="22030-1234")).postal_code == "22030-1234"


async def test_branches_can_be_added_changed_and_removed() -> None:
    world = SetupWorld()
    branch = await world.setup.add_branch(await world.actor(), world.tenant_id, BRANCH)
    assert branch.phone == "+17035550142"
    assert (await _statuses(world))["branches"] == "completed"

    renamed = BranchInput(name="North Office", address=ADDRESS, phone="", npi=VALID_NPI)
    updated = await world.setup.update_branch(
        await world.actor(), world.tenant_id, branch.id, renamed
    )
    assert (updated.name, updated.npi, updated.created_at) == ("North Office", VALID_NPI, NOW)
    assert [
        item.name for item in await world.setup.branches(await world.actor(), world.tenant_id)
    ] == ["North Office"]

    await world.setup.delete_branch(await world.actor(), world.tenant_id, branch.id)
    assert (await _statuses(world))["branches"] == "pending"
    with pytest.raises(NotFoundError):
        await world.setup.delete_branch(await world.actor(), world.tenant_id, branch.id)
    with pytest.raises(ValidationError):
        await world.setup.add_branch(
            await world.actor(),
            world.tenant_id,
            BranchInput(name=" ", address=ADDRESS, phone="", npi=""),
        )


async def test_a_branch_of_another_tenant_cannot_be_changed() -> None:
    world = SetupWorld()
    branch = await world.setup.add_branch(await world.actor(), world.tenant_id, BRANCH)
    other_tenant = uuid4()
    with pytest.raises(NotFoundError):
        await world.setup.update_branch(await world.actor(), other_tenant, branch.id, BRANCH)
    with pytest.raises(NotFoundError):
        await world.setup.delete_branch(await world.actor(), other_tenant, branch.id)


async def test_adding_a_branch_clears_an_earlier_skip() -> None:
    world = SetupWorld(organization_type="business")
    await world.setup.skip(await world.actor(), world.tenant_id, "branches")
    await world.setup.add_branch(await world.actor(), world.tenant_id, BRANCH)
    await world.setup.delete_branch(
        await world.actor(),
        world.tenant_id,
        (await world.setup.branches(await world.actor(), world.tenant_id))[0].id,
    )
    assert (await _statuses(world))["branches"] == "pending"


async def test_go_live_needs_the_required_sections_and_sends_the_tenant_for_approval() -> None:
    world = SetupWorld()
    with pytest.raises(ConflictError, match="required setup sections"):
        await world.setup.request_go_live(await world.actor(), world.tenant_id)

    await world.setup.save_profile(await world.actor(), world.tenant_id, PROFILE)
    await world.setup.add_branch(await world.actor(), world.tenant_id, BRANCH)
    _tenant, checklist = await world.setup.checklist(await world.actor(), world.tenant_id)
    assert checklist.can_request_go_live is True

    await world.setup.request_go_live(await world.actor(), world.tenant_id)
    assert world.tenants.rows[world.tenant_id].lifecycle_status == "pending_approval"
    assert world.outbox.events[-1][1] == GO_LIVE_REQUESTED.type
    with pytest.raises(ConflictError, match="not in setup"):
        await world.setup.request_go_live(await world.actor(), world.tenant_id)


async def test_only_an_administrator_changes_setup_but_a_member_can_read_it() -> None:
    world = SetupWorld()
    member = await world.actor(world.join("member@example.test", "member"))
    assert (await world.setup.checklist(member, world.tenant_id))[1].total == 3
    assert (await world.setup.profile(member, world.tenant_id)).legal_name == ""
    for attempt in (
        lambda: world.setup.save_profile(member, world.tenant_id, PROFILE),
        lambda: world.setup.add_branch(member, world.tenant_id, BRANCH),
        lambda: world.setup.skip(member, world.tenant_id, "users"),
        lambda: world.setup.request_go_live(member, world.tenant_id),
        lambda: world.people.members(member, world.tenant_id),
        lambda: world.people.invite(member, world.tenant_id, email="x@example.test", role="member"),
    ):
        with pytest.raises(PermissionDeniedError):
            await attempt()


async def test_someone_with_no_membership_is_refused_and_staff_are_allowed() -> None:
    world = SetupWorld()
    stranger = Actor(user_id=uuid4(), is_staff=False, role=None)
    with pytest.raises(PermissionDeniedError):
        await world.setup.checklist(stranger, world.tenant_id)
    staff = Actor(user_id=uuid4(), is_staff=True, role=None)
    assert (await world.setup.checklist(staff, world.tenant_id))[0].name == "Example Clinic"
    await world.setup.save_profile(staff, world.tenant_id, PROFILE)


async def test_inviting_queues_an_event_that_names_the_invitation_and_no_token() -> None:
    world = SetupWorld()
    invitation = await world.people.invite(
        await world.actor(), world.tenant_id, email="  New.Person@Example.TEST ", role="member"
    )
    assert invitation.email == "new.person@example.test"
    assert invitation.invited_by == world.owner_id
    assert invitation.state(now=NOW) == "pending"
    tenant_id, event_type, payload = world.outbox.events[-1]
    assert (tenant_id, event_type) == (world.tenant_id, INVITATION_REQUESTED.type)
    assert payload == {"invitation_id": str(invitation.id)}
    assert (await _statuses(world))["users"] == "completed"


async def test_invitation_rules() -> None:
    world = SetupWorld()
    owner = await world.actor()
    world.join("already@example.test", "member")
    with pytest.raises(ConflictError, match="already a member"):
        await world.people.invite(
            owner, world.tenant_id, email="already@example.test", role="member"
        )
    with pytest.raises(ValidationError):
        await world.people.invite(owner, world.tenant_id, email="not-an-email", role="member")
    with pytest.raises(ValidationError):
        await world.people.invite(owner, world.tenant_id, email="a@example.test", role="owner")

    first = await world.people.invite(owner, world.tenant_id, email="a@example.test", role="admin")
    with pytest.raises(ConflictError, match="already open"):
        await world.people.invite(owner, world.tenant_id, email="A@example.test", role="member")

    events_before = len(world.outbox.events)
    await world.people.resend(owner, world.tenant_id, first.id)
    assert len(world.outbox.events) == events_before + 1

    await world.people.revoke(owner, world.tenant_id, first.id)
    assert world.invitations.rows[first.id].state(now=NOW) == "revoked"
    with pytest.raises(ConflictError, match="already closed"):
        await world.people.resend(owner, world.tenant_id, first.id)
    await world.people.invite(owner, world.tenant_id, email="a@example.test", role="member")
    with pytest.raises(NotFoundError):
        await world.people.revoke(owner, uuid4(), first.id)


def test_an_invitation_expires_but_stays_open_for_a_resend() -> None:
    invitation = Invitation(
        id=uuid4(),
        tenant_id=uuid4(),
        email="a@example.test",
        role="member",
        invited_by=uuid4(),
        created_at=NOW,
        expires_at=NOW + INVITATION_LIFETIME,
        accepted_at=None,
        revoked_at=None,
    )
    assert invitation.state(now=NOW + timedelta(days=6)) == "pending"
    assert invitation.state(now=NOW + timedelta(days=7)) == "expired"
    assert invitation.is_open is True


async def test_members_are_listed_with_names_and_roles() -> None:
    world = SetupWorld()
    world.join("member@example.test", "member")
    listed = await world.people.members(await world.actor(), world.tenant_id)
    assert [(item.email, item.role) for item in listed] == [
        ("owner@example.test", "owner"),
        ("member@example.test", "member"),
    ]


async def test_roles_can_change_but_the_tenant_always_keeps_an_administrator() -> None:
    world = SetupWorld()
    owner = await world.actor()
    member_id = world.join("member@example.test", "member")
    admin_id = world.join("admin@example.test", "admin")

    await world.people.change_role(owner, world.tenant_id, member_id, "admin")
    assert (await world.members.get(world.tenant_id, member_id)).role == "admin"  # pyright: ignore[reportOptionalMemberAccess]
    await world.people.change_role(owner, world.tenant_id, member_id, "member")

    with pytest.raises(ConflictError, match="owner cannot be changed"):
        await world.people.change_role(
            await world.actor(admin_id), world.tenant_id, world.owner_id, "member"
        )
    with pytest.raises(ConflictError, match="owner cannot be changed"):
        await world.people.remove(await world.actor(admin_id), world.tenant_id, world.owner_id)
    with pytest.raises(ValidationError):
        await world.people.change_role(owner, world.tenant_id, member_id, "owner")
    with pytest.raises(NotFoundError):
        await world.people.remove(owner, world.tenant_id, uuid4())

    await world.people.remove(owner, world.tenant_id, admin_id)
    assert await world.members.get(world.tenant_id, admin_id) is None
    # Only what happened is in the audit log; the refused attempts are not.
    assert world.audit.actions == ["people.role_change", "people.role_change", "people.remove"]
    assert world.audit.entries[0].detail == {"before": "member", "after": "admin"}
    assert world.audit.entries[-1].target_id == str(admin_id)


async def test_the_last_administrator_cannot_be_removed_or_demoted() -> None:
    # A tenant whose only administrator is an admin, as after a future ownership change.
    world = SetupWorld()
    world.members.rows = [item for item in world.members.rows if item.user_id != world.owner_id]
    only_admin = world.join("admin@example.test", "admin")
    world.join("member@example.test", "member")
    actor = await world.actor(only_admin)

    with pytest.raises(ConflictError, match="at least one administrator"):
        await world.people.remove(actor, world.tenant_id, only_admin)
    with pytest.raises(ConflictError, match="at least one administrator"):
        await world.people.change_role(actor, world.tenant_id, only_admin, "member")

    second = world.join("second@example.test", "admin")
    await world.people.change_role(actor, world.tenant_id, only_admin, "member")
    assert (await world.members.get(world.tenant_id, second)).role == "admin"  # pyright: ignore[reportOptionalMemberAccess]


async def test_people_in_another_tenant_are_not_reachable_through_this_one() -> None:
    world = SetupWorld()
    other_tenant = uuid4()
    outsider = world.join("outsider@example.test", "member", tenant_id=other_tenant)
    with pytest.raises(NotFoundError):
        await world.people.remove(await world.actor(), world.tenant_id, outsider)
    assert await world.members.get(other_tenant, outsider) is not None
    assert outsider not in {
        item.user_id for item in await world.people.members(await world.actor(), world.tenant_id)
    }


def test_the_invitation_email_keeps_the_token_out_of_the_request_path() -> None:
    token = new_invitation_token()
    subject, body = invitation_email(
        organization="Example Clinic",
        role="member",
        web_base_url="https://app.example.test/",
        token=token,
    )
    assert "Example Clinic" in subject
    assert f"https://app.example.test/accept-invite#token={token}" in body
    assert "?token=" not in body
    assert "as Member" in body
    assert len(hash_invitation_token(token)) == 64
    assert hash_invitation_token(token) != token
