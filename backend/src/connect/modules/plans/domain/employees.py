"""The AI employees an organization can hire.

The list lives in code because an employee is code: adding one means shipping it. What
each one costs is data, a plan of kind `employee` that staff edit in the admin portal.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Employee:
    key: str
    name: str
    role: str
    summary: str
    # What it does, in plain words, shown on its card.
    points: tuple[str, ...]
    # False for an employee that is announced but cannot be hired yet.
    available: bool
    # Said on the card when part of the job is not built yet.
    notice: str = ""


CATALOG: tuple[Employee, ...] = (
    Employee(
        key="outbound_sales",
        name="Sam",
        role="Outbound Sales",
        summary="Sam writes to your leads by email and tells you who is interested.",
        points=(
            "You give Sam a list of people.",
            "Sam writes to each one from your own email address.",
            "Sam stops when someone asks, and keeps a do-not-contact list.",
        ),
        available=True,
        notice="Sam sends from your own Google mailbox, such as a Wix or Google Workspace address.",
    ),
    Employee(
        key="customer_service",
        name="Jess",
        role="Customer Service",
        summary="Jess looks after the people who contact your business.",
        points=("Not ready yet. We'll show it here when you can hire it.",),
        available=False,
    ),
)

_BY_KEY = {employee.key: employee for employee in CATALOG}


def find_employee(key: str) -> Employee | None:
    return _BY_KEY.get(key.strip().lower())
