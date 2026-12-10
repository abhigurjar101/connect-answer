"""Employee runtimes registered for the product, and the AI agents that only draft."""

from connect.ai import EMPLOYEES
from connect.ai.agents.domain import SPECS


def registered_employees() -> tuple[str, ...]:
    return EMPLOYEES


def registered_agents() -> tuple[str, ...]:
    """The agents' keys in the AI employee list, which staff switch on per organization."""
    return tuple(spec.employee for spec in SPECS.values())
