"""A branch's billing identity: each field's rule, one default branch for billing, the tax
id kept when the browser leaves it out, and deactivating a branch. All values are
invented; 1234567893 is the sample NPI CMS publishes for check-digit testing."""

from dataclasses import replace

import pytest

from connect.modules.tenants.api.setup_schemas import BranchBody, BranchResponse
from connect.modules.tenants.application.setup import BranchInput
from connect.modules.tenants.domain.organization import (
    Address,
    clean_npi,
    clean_ptan,
    clean_taxonomy_code,
    clean_time_zone,
)
from connect.modules.tenants.tests.setup_fakes import SetupWorld
from connect.platform.common.errors import ConflictError, PermissionDeniedError, ValidationError

ADDRESS = Address(line1="100 Main St", city="Fairfax", state="VA", postal_code="22030")
VALID_NPI = "1234567893"
PLAIN = BranchInput(name="Main Office", address=ADDRESS, phone="", npi="")
BILLING = replace(
    PLAIN,
    npi=VALID_NPI,
    tax_id="12-3456789",
    ptan="ab12345",
    taxonomy_code="332b00000x",
    time_zone="America/Chicago",
    default_billing=True,
)


def test_each_billing_field_is_optional_and_checked_when_given() -> None:
    assert clean_npi("") == clean_ptan(" ") == clean_taxonomy_code("") == clean_time_zone("") == ""
    assert clean_npi("123-456-7893") == VALID_NPI
    with pytest.raises(ValidationError):
        clean_npi("1234567890")  # wrong check digit
    with pytest.raises(ValidationError):
        clean_npi("123456789")  # nine digits
    assert clean_ptan("ab-12 345") == "AB12345"
    with pytest.raises(ValidationError):
        clean_ptan("AB#123")
    with pytest.raises(ValidationError):
        clean_ptan("A" * 16)
    assert clean_taxonomy_code(" 332b00000x ") == "332B00000X"
    for wrong in ("332B00000", "332B000000", "332B0000-X"):
        with pytest.raises(ValidationError):
            clean_taxonomy_code(wrong)
    assert clean_time_zone(" America/New_York ") == "America/New_York"
    for wrong in ("Eastern", "America/Nowhere", "../etc/passwd"):
        with pytest.raises(ValidationError):
            clean_time_zone(wrong)


async def test_a_branch_without_billing_details_is_saved_as_before() -> None:
    world = SetupWorld(organization_type="business")
    branch = await world.setup.add_branch(await world.actor(), world.tenant_id, PLAIN)
    assert (branch.tax_id, branch.ptan, branch.taxonomy_code, branch.time_zone) == ("",) * 4
    assert branch.default_billing is False and branch.active is True
    assert branch.tax_id_last4 == ""
    assert (branch.legacy_id, branch.source) == (None, None)


async def test_the_billing_identity_is_cleaned_and_only_the_last_four_are_shown() -> None:
    world = SetupWorld()
    branch = await world.setup.add_branch(await world.actor(), world.tenant_id, BILLING)
    assert (branch.npi, branch.tax_id, branch.ptan, branch.taxonomy_code) == (
        VALID_NPI,
        "12-3456789",
        "AB12345",
        "332B00000X",
    )
    assert branch.tax_id_last4 == "6789"
    with pytest.raises(ValidationError):
        await world.setup.add_branch(
            await world.actor(), world.tenant_id, replace(BILLING, tax_id="12345")
        )


async def test_the_tax_id_is_kept_when_left_out_and_removed_when_empty() -> None:
    world = SetupWorld()
    actor = await world.actor()
    branch = await world.setup.add_branch(actor, world.tenant_id, BILLING)
    kept = await world.setup.update_branch(
        actor, world.tenant_id, branch.id, replace(BILLING, name="North", tax_id=None)
    )
    assert (kept.name, kept.tax_id) == ("North", "12-3456789")
    changed = await world.setup.update_branch(
        actor, world.tenant_id, branch.id, replace(BILLING, tax_id="98 7654321")
    )
    assert changed.tax_id == "98-7654321"
    removed = await world.setup.update_branch(
        actor, world.tenant_id, branch.id, replace(BILLING, tax_id="")
    )
    assert removed.tax_id == "" and removed.tax_id_last4 == ""


async def test_only_one_branch_is_the_default_for_billing() -> None:
    world = SetupWorld()
    actor = await world.actor()
    first = await world.setup.add_branch(actor, world.tenant_id, BILLING)
    second = await world.setup.add_branch(
        actor, world.tenant_id, replace(BILLING, name="Second Office")
    )
    defaults = [b.id for b in await world.branches.list(world.tenant_id) if b.default_billing]
    assert defaults == [second.id]
    assert await world.branches.default_billing(world.tenant_id) == second
    await world.setup.update_branch(actor, world.tenant_id, first.id, BILLING)
    defaults = [b.id for b in await world.branches.list(world.tenant_id) if b.default_billing]
    assert defaults == [first.id]


async def test_a_branch_is_deactivated_and_reactivated_but_not_while_it_is_the_default() -> None:
    world = SetupWorld()
    actor = await world.actor()
    default = await world.setup.add_branch(actor, world.tenant_id, BILLING)
    other = await world.setup.add_branch(actor, world.tenant_id, replace(PLAIN, name="Annex"))
    with pytest.raises(ConflictError, match="default for billing"):
        await world.setup.set_branch_active(actor, world.tenant_id, default.id, False)
    off = await world.setup.set_branch_active(actor, world.tenant_id, other.id, False)
    assert off.active is False
    # Saving an inactive branch keeps it inactive, and it cannot become the default.
    saved = await world.setup.update_branch(actor, world.tenant_id, other.id, PLAIN)
    assert saved.active is False
    with pytest.raises(ConflictError, match="reactivate"):
        await world.setup.update_branch(
            actor, world.tenant_id, other.id, replace(PLAIN, default_billing=True)
        )
    # Only active branches count for the setup checklist.
    _tenant, checklist = await world.setup.checklist(actor, world.tenant_id)
    assert next(s for s in checklist.sections if s.key == "branches").status == "completed"
    on = await world.setup.set_branch_active(actor, world.tenant_id, other.id, True)
    assert on.active is True


async def test_a_member_cannot_deactivate_a_branch() -> None:
    world = SetupWorld()
    branch = await world.setup.add_branch(await world.actor(), world.tenant_id, PLAIN)
    member = await world.actor(world.join("member@example.test", "member"))
    with pytest.raises(PermissionDeniedError):
        await world.setup.set_branch_active(member, world.tenant_id, branch.id, False)


async def test_the_browser_gets_the_last_four_of_the_tax_id_and_never_the_rest() -> None:
    world = SetupWorld()
    branch = await world.setup.add_branch(await world.actor(), world.tenant_id, BILLING)
    shown = BranchResponse.of(branch).model_dump(mode="json")
    assert "tax_id" not in shown and shown["tax_id_last4"] == "6789"
    assert all("3456789" not in str(v) for k, v in shown.items() if k not in ("id", "npi"))
    assert (shown["default_billing"], shown["active"], shown["ptan"]) == (True, True, "AB12345")
    # A form sent without the tax id keeps the one saved.
    assert BranchBody(name="Main Office").to_input().tax_id is None
    assert BranchBody(name="Main Office", tax_id="").to_input().tax_id == ""
