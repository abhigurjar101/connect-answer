"""The AI employees an organization can have.

The list lives in code because an employee is code: adding one means shipping it.

There are two kinds. One a client hires for itself at a listed monthly price, a plan of
kind `employee` edited in the admin portal. The other has no listed price, because it is
agreed with each client: Connect Answer switches it on for that client in the admin
portal, and the client can neither hire it nor stop it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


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
    # True when Connect Answer switches it on for each client. It has no listed price
    # and the client never hires or cancels it.
    by_admin: bool = False
    # `service`: a part of Connect Answer switched on per client in the same way (it has a
    # plan row and a switch), which is not an AI employee and is not on the team page.
    kind: Literal["employee", "service"] = "employee"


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
)

_BY_KEY = {employee.key: employee for employee in CATALOG}


def find_employee(key: str) -> Employee | None:
    return _BY_KEY.get(key.strip().lower())
