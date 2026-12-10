"""Who is paid for an order: the organization's default branch for billing, through the
`BillingBranch` port, with Intake's own setting for any value the branch leaves empty.
All values are invented."""

from uuid import UUID

from connect.modules.intake.application.engine import Engine
from connect.modules.intake.domain.rules import Branch
from connect.modules.intake.tests.fakes import TENANT, World


class OneBranch:
    def __init__(self, branch: Branch | None) -> None:
        self.branch = branch
        self.asked: list[UUID] = []

    async def default_billing(self, tenant_id: UUID) -> Branch | None:
        self.asked.append(tenant_id)
        return self.branch


def _engine(world: World, billing: OneBranch | None) -> Engine:
    return Engine(
        world.store,
        world.outside,
        lists=world.lists,
        directory=world.directory,
        payers=world.payers,
        contacts=world.contacts,
        profiles=world.profiles,
        policies=world.policies,
        authorizations=world.authorizations,
        messaging=world.messaging,
        billing=billing,
    )


async def test_without_a_default_branch_intake_keeps_its_own_setting() -> None:
    world = World()
    agent = world.store.agents[TENANT]
    assert await _engine(world, None).billing_provider(agent) == agent.branch
    nobody = OneBranch(None)
    assert await _engine(world, nobody).billing_provider(agent) == agent.branch
    assert nobody.asked == [TENANT]


async def test_each_value_the_branch_has_is_used_and_an_empty_one_falls_back() -> None:
    world = World()
    agent = world.store.agents[TENANT]
    full = OneBranch(Branch("North Office", "1234567893", "123456789"))
    assert await _engine(world, full).billing_provider(agent) == Branch(
        "North Office", "1234567893", "123456789"
    )
    only_npi = OneBranch(Branch("", "1234567893", ""))
    assert await _engine(world, only_npi).billing_provider(agent) == Branch(
        agent.branch.name, "1234567893", agent.branch.tax_id
    )
