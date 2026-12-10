"""Healthcare Core readiness beside the setup checklist, and parent and child branches
(master prompt 3A and 14B): a business outside healthcare sees nothing new, the six
sections and their percent are unchanged, readiness per feature names what is missing with
where to set it up, the setup order follows its dependencies, and a branch tree never
loops. All names and numbers are invented."""

from dataclasses import replace
from datetime import date, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.tenants.application.setup import Actor, BranchInput, OrganizationSetup
from connect.modules.tenants.domain.branch_tree import (
    MAX_DEPTH,
    BranchLink,
    check_link,
    parents_on,
    top_of,
    tree,
)
from connect.modules.tenants.domain.onboarding import (
    FEATURES,
    HealthcareFacts,
    SetupCounts,
    build_healthcare,
    feature_readiness,
    parse_feature,
    setup_suggestions,
)
from connect.modules.tenants.domain.organization import Address
from connect.modules.tenants.tests.setup_fakes import NOW, MemoryBranches, SetupWorld
from connect.platform.common.errors import (
    ConflictError,
    PermissionDeniedError,
    ValidationError,
)

ADDRESS = Address(line1="1 Sample Way", city="Faketown", state="VA", postal_code="22030")
NPI = "1234567893"
FULL = SetupCounts(
    order_types_listed=13,
    order_types_with_items=2,
    doctors=4,
    payers=3,
    fee_schedules=1,
    hcpcs_codes=7000,
    icd_codes=74000,
)


class MemoryLinks:
    """`BranchLinkStore` over the in-memory branches."""

    def __init__(self, branches: MemoryBranches) -> None:
        self._branches = branches

    async def links(self, tenant_id: UUID) -> list[BranchLink]:
        return [
            BranchLink(b.id, b.parent_branch_id, b.parent_from, b.parent_until)
            for b in await self._branches.list(tenant_id)
        ]

    async def set_link(self, tenant_id: UUID, link: BranchLink, *, now: datetime) -> bool:
        found = await self._branches.get(tenant_id, link.branch_id)
        if found is None:
            return False
        self._branches.rows[found.id] = replace(
            found,
            parent_branch_id=link.parent_id,
            parent_from=link.starts_on if link.parent_id else None,
            parent_until=link.ends_on if link.parent_id else None,
        )
        return True


class FixedCounts:
    def __init__(self, counts: SetupCounts) -> None:
        self.counts_given = counts
        self.asked = 0

    async def counts(self, tenant_id: UUID) -> SetupCounts:
        self.asked += 1
        return self.counts_given


def _setup(world: SetupWorld, counts: SetupCounts | FixedCounts | None = None) -> OrganizationSetup:
    source = counts if isinstance(counts, FixedCounts) else None
    if isinstance(counts, SetupCounts):
        source = FixedCounts(counts)
    return OrganizationSetup(
        tenants=world.tenants,
        profiles=world.profiles,
        branches=world.branches,
        skips=world.skips,
        members=world.members,
        invitations=world.invitations,
        outbox=world.outbox,
        clock=lambda: NOW,
        links=MemoryLinks(world.branches),
        healthcare=source,
    )


NOTHING = SetupCounts()


def _facts(counts: SetupCounts = NOTHING, **extra: object) -> HealthcareFacts:
    values: dict[str, object] = {
        "medical": True,
        "counts": counts,
        "users_done": False,
        "branch_count": 0,
        "branch_with_npi": False,
        "billing_branch_ready": False,
    }
    values.update(extra)
    return HealthcareFacts(**values)  # type: ignore[arg-type]


# ---- readiness ---------------------------------------------------------------------------


async def test_a_business_outside_healthcare_sees_nothing_new() -> None:
    world = SetupWorld(organization_type="business")
    counts = FixedCounts(FULL)
    setup = _setup(world, counts)
    actor = await world.actor()
    found = await setup.healthcare(actor, world.tenant_id)
    assert (found.applies, found.sections, found.suggestions, found.features) == (
        False,
        (),
        (),
        (),
    )
    for feature in FEATURES:
        answer = await setup.readiness(actor, world.tenant_id, feature)
        assert (answer.applies, answer.ready, answer.missing) == (False, True, ())
    # Nothing is read from the other modules for a business.
    assert counts.asked == 0


async def test_the_six_sections_and_their_percent_do_not_change() -> None:
    plain_world = SetupWorld()
    with_world = SetupWorld()
    _t, plain = await plain_world.setup.checklist(await plain_world.actor(), plain_world.tenant_id)
    _t, beside = await _setup(with_world, FULL).checklist(
        await with_world.actor(), with_world.tenant_id
    )
    assert [s.key for s in beside.sections] == [
        "organization_profile",
        "branches",
        "users",
        "branding",
        "communication",
        "compliance",
    ]
    assert (beside.percent, beside.completed, beside.total, beside.can_request_go_live) == (
        plain.percent,
        plain.completed,
        plain.total,
        plain.can_request_go_live,
    )


async def test_a_new_medical_organization_sees_what_is_missing_with_links() -> None:
    world = SetupWorld()
    found = await _setup(world, SetupCounts()).healthcare(await world.actor(), world.tenant_id)
    assert found.applies
    assert [(s.key, s.status) for s in found.sections] == [
        ("order_types", "pending"),
        ("doctors", "pending"),
        ("payers", "pending"),
        ("fee_schedules", "pending"),
        ("code_catalogs", "pending"),
    ]
    billing = next(item for item in found.features if item.feature == "billing")
    assert not billing.ready
    assert [(m.key, m.link) for m in billing.missing] == [
        ("billing_branch", "/app/branches"),
        ("order_types", "/app/orders?tab=settings"),
        ("payers", "/app/coverage?tab=payers"),
        ("fee_schedules", "/app/pricing"),
        ("hcpcs_catalog", "/app/lists"),
        ("icd_catalog", "/app/orders?tab=settings"),
    ]
    assert found.next_step is not None and found.next_step.key == "users"


async def test_a_feature_is_ready_without_another_features_setup() -> None:
    world = SetupWorld()
    await world.setup.add_branch(
        await world.actor(),
        world.tenant_id,
        BranchInput(name="Main", address=ADDRESS, phone="(703) 555-0142", npi=NPI),
    )
    counts = SetupCounts(payers=2)
    setup = _setup(world, counts)
    actor = await world.actor()
    eligibility = await setup.readiness(actor, world.tenant_id, "eligibility")
    assert (eligibility.ready, eligibility.missing) == (True, ())
    # Billing still needs its own setup; eligibility is not blocked by it.
    billing = await setup.readiness(actor, world.tenant_id, "billing")
    assert not billing.ready and "fee_schedules" in {m.key for m in billing.missing}


async def test_billing_needs_a_default_branch_with_its_npi_and_tax_id() -> None:
    world = SetupWorld()
    actor = await world.actor()
    branch = await world.setup.add_branch(
        actor,
        world.tenant_id,
        BranchInput(name="Main", address=ADDRESS, phone="", npi=NPI, default_billing=True),
    )
    setup = _setup(world, FULL)
    missing = await setup.readiness(actor, world.tenant_id, "billing")
    assert [m.key for m in missing.missing] == ["billing_branch"]
    await world.setup.update_branch(
        actor,
        world.tenant_id,
        branch.id,
        BranchInput(
            name="Main",
            address=ADDRESS,
            phone="",
            npi=NPI,
            tax_id="12-3456789",
            default_billing=True,
        ),
    )
    ready = await setup.readiness(actor, world.tenant_id, "billing")
    assert (ready.ready, ready.missing) == (True, ())
    assert {d.key for d in ready.done} >= {"billing_branch", "fee_schedules"}


async def test_readiness_needs_a_member() -> None:
    world = SetupWorld()
    stranger = Actor(user_id=uuid4(), is_staff=False, role=None)
    with pytest.raises(PermissionDeniedError):
        await _setup(world, FULL).healthcare(stranger, world.tenant_id)


def test_the_setup_order_follows_its_dependencies() -> None:
    nothing = setup_suggestions(_facts())
    assert [s.key for s in nothing] == [
        "users",
        "branch",
        "order_types",
        "doctors",
        "payers",
        "fee_schedules",
        "code_catalogs",
    ]
    waiting = {s.key: s.waiting_for for s in nothing}
    assert waiting["order_types"] == ("branch",)
    assert waiting["fee_schedules"] == ("order_types", "payers")
    # The code catalogs are system data: they never wait.
    assert waiting["code_catalogs"] == ()
    later = setup_suggestions(
        _facts(SetupCounts(order_types_with_items=1, payers=1), branch_count=1, users_done=True)
    )
    assert {s.key: s.done for s in later}["order_types"] is True
    assert {s.key: s.waiting_for for s in later}["fee_schedules"] == ()


def test_everything_set_up_is_ready_everywhere() -> None:
    facts = _facts(
        FULL, users_done=True, branch_count=2, branch_with_npi=True, billing_branch_ready=True
    )
    found = build_healthcare(facts)
    assert all(s.status == "completed" for s in found.sections)
    assert all(item.ready for item in found.features)
    assert found.next_step is None
    assert feature_readiness(facts, "intake").ready


def test_a_feature_name_must_be_known() -> None:
    assert parse_feature("orders") == "orders"
    with pytest.raises(ValidationError):
        parse_feature("payroll")


# ---- parent and child branches -----------------------------------------------------------


async def _branches(world: SetupWorld, *names: str) -> list[UUID]:
    actor = await world.actor()
    found: list[UUID] = []
    for name in names:
        branch = await world.setup.add_branch(
            actor, world.tenant_id, BranchInput(name=name, address=ADDRESS, phone="", npi="")
        )
        found.append(branch.id)
    return found


async def test_branches_form_a_tree_with_dates() -> None:
    world = SetupWorld()
    north, east, west = await _branches(world, "North Region", "East Office", "West Office")
    setup = _setup(world)
    actor = await world.actor()
    await setup.set_branch_parent(actor, world.tenant_id, east, parent_id=north)
    saved = await setup.set_branch_parent(
        actor, world.tenant_id, west, parent_id=north, starts_on=date(2027, 1, 1)
    )
    assert (saved.parent_branch_id, saved.parent_from) == (north, date(2027, 1, 1))
    today = await setup.branch_tree(actor, world.tenant_id, on=date(2026, 12, 6))
    assert [(n.name, n.depth) for n in today] == [
        ("North Region", 0),
        ("East Office", 1),
        ("West Office", 0),
    ]
    later = await setup.branch_tree(actor, world.tenant_id, on=date(2027, 2, 1))
    assert [(n.name, n.depth) for n in later] == [
        ("North Region", 0),
        ("East Office", 1),
        ("West Office", 1),
    ]
    # Saving the branch keeps its parent; only its own use case changes it.
    kept = await world.setup.update_branch(
        actor, world.tenant_id, east, BranchInput(name="East", address=ADDRESS, phone="", npi="")
    )
    assert kept.parent_branch_id == north
    top = await setup.set_branch_parent(actor, world.tenant_id, east, parent_id=None)
    assert top.parent_branch_id is None


async def test_a_branch_tree_never_loops() -> None:
    world = SetupWorld()
    a, b, c = await _branches(world, "A", "B", "C")
    setup = _setup(world)
    actor = await world.actor()
    with pytest.raises(ConflictError, match="its own parent"):
        await setup.set_branch_parent(actor, world.tenant_id, a, parent_id=a)
    await setup.set_branch_parent(actor, world.tenant_id, b, parent_id=a)
    await setup.set_branch_parent(actor, world.tenant_id, c, parent_id=b)
    with pytest.raises(ConflictError, match="loop"):
        await setup.set_branch_parent(actor, world.tenant_id, a, parent_id=c)
    # A loop is refused whatever the dates.
    with pytest.raises(ConflictError, match="loop"):
        await setup.set_branch_parent(
            actor, world.tenant_id, a, parent_id=c, starts_on=date(2030, 1, 1)
        )
    with pytest.raises(ValidationError):
        await setup.set_branch_parent(actor, world.tenant_id, a, parent_id=uuid4())
    with pytest.raises(ValidationError):
        await setup.set_branch_parent(
            actor,
            world.tenant_id,
            c,
            parent_id=a,
            starts_on=date(2027, 2, 1),
            ends_on=date(2027, 1, 1),
        )


async def test_only_an_administrator_changes_the_tree_and_an_inactive_parent_is_refused() -> None:
    world = SetupWorld()
    a, b = await _branches(world, "A", "B")
    setup = _setup(world)
    member = world.join("member@example.test", "member")
    with pytest.raises(PermissionDeniedError):
        await setup.set_branch_parent(await world.actor(member), world.tenant_id, b, parent_id=a)
    actor = await world.actor()
    await world.setup.set_branch_active(actor, world.tenant_id, a, False)
    with pytest.raises(ConflictError, match="reactivate"):
        await setup.set_branch_parent(actor, world.tenant_id, b, parent_id=a)


def test_a_tree_is_never_deeper_than_allowed() -> None:
    ids = [uuid4() for _ in range(MAX_DEPTH + 1)]
    links = [BranchLink(ids[i + 1], ids[i]) for i in range(MAX_DEPTH - 1)]
    with pytest.raises(ConflictError, match="levels"):
        check_link(BranchLink(ids[MAX_DEPTH], ids[MAX_DEPTH - 1]), links, ids)
    check_link(BranchLink(ids[MAX_DEPTH - 1], ids[MAX_DEPTH - 2]), links[:-1], ids)


def test_the_top_branch_and_a_tree_with_a_loop_from_storage() -> None:
    a, b, c = uuid4(), uuid4(), uuid4()
    parents = parents_on([BranchLink(b, a), BranchLink(c, b)], date(2026, 12, 6))
    assert top_of(c, parents) == a and top_of(a, parents) == a
    # A loop the database somehow holds is shown at the top, never walked forever.
    looped = [BranchLink(a, b), BranchLink(b, a)]
    nodes = tree([(a, "A", True), (b, "B", True)], looped, date(2026, 12, 6))
    assert sorted(n.name for n in nodes) == ["A", "B"]
