"""The old Branch Office page's details, the sealed bank account, the delivery ticket
templates, the company's contact values and people's work profiles. All values are
invented; 1234567893 is the sample NPI CMS publishes for check-digit testing."""

from dataclasses import replace
from datetime import datetime
from uuid import UUID

import pytest

from connect.modules.tenants.api.setup_schemas import BranchBody, BranchResponse
from connect.modules.tenants.application.setup import BranchInput, ProfileInput
from connect.modules.tenants.application.staff_profiles import StaffProfiles
from connect.modules.tenants.domain.branch_details import (
    BranchDetails,
    TicketTemplate,
    branch_details_of,
    stored_branch_details,
)
from connect.modules.tenants.domain.organization import Address
from connect.modules.tenants.domain.staff_profile import (
    StaffProfile,
    staff_profile_of,
    stored_staff_profile,
)
from connect.modules.tenants.tests.setup_fakes import SetupWorld
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)

ADDRESS = Address(line1="100 Main St", city="Fairfax", state="VA", postal_code="22030")
PLAIN = BranchInput(name="Main Office", address=ADDRESS, phone="", npi="")
DETAILS = BranchDetails(
    in_house=True,
    default_branch=True,
    company="Example Clinic",
    tax_id_type="ein",
    branch_no=" 12 ",
    performing_clia="05d0123456",
    facility_contract_type="contracted",
    rendering_npi="1234567893",
    shared_taxonomy_24j="332b00000x",
    payment_provider="run_payments",
    preferred_contact_method="fax",
    alternate_phone="(555) 010-0100",
    fax="1-555-010-0101",
    email="branch@example.test",
    pay_to=Address(line1="PO Box 1", city="Fairfax", state="va", postal_code="22030"),
)


async def test_the_details_are_cleaned_kept_and_the_bank_account_only_shows_four() -> None:
    world = SetupWorld()
    actor = await world.actor()
    branch = await world.setup.add_branch(
        actor, world.tenant_id, replace(PLAIN, details=DETAILS, bank_account="0001 2345 6789")
    )
    assert branch.details is not None
    assert branch.details.performing_clia == "05D0123456"
    assert branch.details.shared_taxonomy_24j == "332B00000X"
    assert branch.details.branch_no == "12"
    assert (branch.details.alternate_phone, branch.details.fax) == ("5550100100", "5550100101")
    assert branch.details.pay_to.state == "VA"
    assert branch.bank_account == "000123456789" and branch.bank_account_last4 == "6789"
    shown = BranchResponse.of(branch)
    assert shown.bank_account_last4 == "6789" and "000123456789" not in shown.model_dump_json()

    # Left out, the details and the bank account are kept; an empty account removes it.
    kept = await world.setup.update_branch(actor, world.tenant_id, branch.id, PLAIN)
    assert kept.details == branch.details and kept.bank_account == branch.bank_account
    removed = await world.setup.update_branch(
        actor, world.tenant_id, branch.id, replace(PLAIN, bank_account="")
    )
    assert removed.bank_account == ""


@pytest.mark.parametrize(
    "wrong",
    [
        BranchDetails(tax_id_type="itin"),
        BranchDetails(performing_clia="12345"),
        BranchDetails(rendering_npi="1234567890"),
        BranchDetails(payment_provider="cash"),
        BranchDetails(fax="555-0101"),
        BranchDetails(email="not an email"),
        BranchDetails(pay_to=Address(postal_code="2203")),
    ],
)
async def test_a_wrong_detail_is_refused(wrong: BranchDetails) -> None:
    world = SetupWorld()
    with pytest.raises(ValidationError):
        await world.setup.add_branch(
            await world.actor(), world.tenant_id, replace(PLAIN, details=wrong)
        )


async def test_one_default_branch_and_one_default_npi() -> None:
    world = SetupWorld()
    actor = await world.actor()
    first = await world.setup.add_branch(
        actor,
        world.tenant_id,
        replace(PLAIN, details=BranchDetails(default_branch=True, default_npi=True)),
    )
    second = await world.setup.add_branch(
        actor,
        world.tenant_id,
        replace(PLAIN, name="North", details=BranchDetails(default_branch=True)),
    )
    stored = await world.branches.get(world.tenant_id, first.id)
    assert stored is not None and stored.details is not None
    assert stored.details.default_branch is False and stored.details.default_npi is True
    assert second.details is not None and second.details.default_branch is True


async def test_delivery_ticket_templates_are_added_once_and_switched_off() -> None:
    world = SetupWorld()
    actor = await world.actor()
    branch = await world.setup.add_branch(actor, world.tenant_id, PLAIN)
    added = await world.setup.add_ticket_template(actor, world.tenant_id, branch.id, order_type="")
    assert added.details is not None and len(added.details.ticket_templates) == 1
    entry = added.details.ticket_templates[0]
    assert entry.created_by == actor.user_id and entry.active
    with pytest.raises(ConflictError):
        await world.setup.add_ticket_template(actor, world.tenant_id, branch.id, order_type="")
    off = await world.setup.set_ticket_template_active(
        actor, world.tenant_id, branch.id, entry.id, False
    )
    assert off.details is not None and off.details.ticket_templates[0].active is False
    # A later save of the branch keeps them.
    saved = await world.setup.update_branch(
        actor, world.tenant_id, branch.id, replace(PLAIN, details=BranchDetails(dba="Clinic"))
    )
    assert saved.details is not None and len(saved.details.ticket_templates) == 1
    with pytest.raises(NotFoundError):
        await world.setup.set_ticket_template_active(
            actor, world.tenant_id, branch.id, UUID(int=1), True
        )


def test_the_details_round_trip_through_storage() -> None:
    details = replace(
        DETAILS,
        fee_schedule_id=UUID(int=7),
        ticket_templates=(
            TicketTemplate(
                id=UUID(int=9), order_type="CPAP", created_at=datetime(2026, 1, 2, 3, 4, 5)
            ),
        ),
    )
    again = branch_details_of(stored_branch_details(details))
    assert again == details
    assert branch_details_of({"unknown": 1, "pay_to": "nonsense"}) == BranchDetails()
    body = BranchBody.model_validate({"name": "Main", "details": {"dba": "Trade"}})
    sent = body.to_input().details
    assert sent is not None and sent.dba == "Trade"


async def test_the_company_keeps_its_phone_fax_and_email() -> None:
    world = SetupWorld()
    saved = await world.setup.save_profile(
        await world.actor(),
        world.tenant_id,
        ProfileInput(
            legal_name="Example Clinic",
            tax_id="",
            npi="",
            address=ADDRESS,
            go_live_date=None,
            phone="555-010-0100",
            fax="(555) 010-0101",
            email="office@example.test",
        ),
    )
    assert (saved.phone, saved.fax, saved.email) == (
        "5550100100",
        "5550100101",
        "office@example.test",
    )
    with pytest.raises(ValidationError):
        await world.setup.save_profile(
            await world.actor(),
            world.tenant_id,
            ProfileInput(
                legal_name="Example",
                tax_id="",
                npi="",
                address=ADDRESS,
                go_live_date=None,
                fax="12",
            ),
        )


class MemoryStaffProfiles:
    def __init__(self) -> None:
        self.rows: dict[tuple[UUID, str], StaffProfile] = {}

    async def get(self, tenant_id: UUID, email: str) -> StaffProfile | None:
        return self.rows.get((tenant_id, email))

    async def save(
        self, tenant_id: UUID, email: str, profile: StaffProfile, *, by: UUID, now: datetime
    ) -> None:
        self.rows[(tenant_id, email)] = profile


async def test_a_work_profile_saved_with_the_invitation_is_the_members_after() -> None:
    world = SetupWorld()
    store = MemoryStaffProfiles()
    profiles = StaffProfiles(profiles=store, members=world.members, directory=world.directory)
    owner = await world.actor()
    await profiles.save_for_email(
        owner,
        world.tenant_id,
        " New.Person@Example.test ",
        StaffProfile(first_name=" Ana ", phone="555-010-0199", user_type="technician"),
    )
    member = world.join("new.person@example.test", "member")
    found = await profiles.of_member(owner, world.tenant_id, member)
    assert (found.first_name, found.phone, found.user_type) == ("Ana", "5550100199", "technician")
    changed = await profiles.save_for_member(
        owner, world.tenant_id, member, replace(found, time_zone="America/Chicago")
    )
    assert changed.time_zone == "America/Chicago"
    with pytest.raises(ValidationError):
        await profiles.save_for_member(
            owner, world.tenant_id, member, StaffProfile(skill_set="juggling")
        )
    with pytest.raises(PermissionDeniedError):
        await profiles.of_member(await world.actor(member), world.tenant_id, member)
    with pytest.raises(NotFoundError):
        await profiles.of_member(owner, world.tenant_id, UUID(int=3))
    assert staff_profile_of(stored_staff_profile(changed)) == changed
