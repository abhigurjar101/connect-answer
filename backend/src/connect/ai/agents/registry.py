"""Employee runtimes registered for the product. Execution starts with later modules."""

from connect.ai import EMPLOYEES


def registered_employees() -> tuple[str, ...]:
    return EMPLOYEES
