"""What each staff role may do.

Staff roles are Entra app roles, assigned in Entra by an administrator. Routes check a
permission, never a role name, so this mapping is the only place that knows the roles.
"""

from typing import Literal

from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError

Permission = Literal[
    "tenants.read",
    "tenants.approve",
    "tenants.suspend",
    "tenants.archive",
    "tenants.invite",
    "audit.read",
    "modules.manage",
    "alerts.read",
    "alerts.manage",
    "billing.read",
    "billing.manage",
]

_READ: frozenset[Permission] = frozenset({"tenants.read", "alerts.read", "billing.read"})
_BILLING: frozenset[Permission] = frozenset(
    {"tenants.read", "alerts.read", "billing.read", "billing.manage"}
)
_ADMIN: frozenset[Permission] = frozenset(
    {
        "tenants.read",
        "tenants.approve",
        "tenants.suspend",
        "tenants.invite",
        "audit.read",
        "modules.manage",
        "alerts.read",
        "alerts.manage",
        "billing.read",
        "billing.manage",
    }
)
_ARCHIVE: frozenset[Permission] = frozenset({"tenants.archive"})
_ALL: frozenset[Permission] = _ADMIN | _ARCHIVE

ROLE_PERMISSIONS: dict[str, frozenset[Permission]] = {
    # Every staff token carries `Staff`. On its own it can look but not change.
    "Staff": _READ,
    "Staff.Support": _READ,
    "Staff.Billing": _BILLING,
    "Staff.Admin": _ADMIN,
    "Staff.SuperAdmin": _ALL,
}


# What staff read on the roles screen. Every permission and every role has an entry.
PERMISSION_LABELS: dict[Permission, str] = {
    "tenants.read": "See organizations, their setup, people, and module access",
    "tenants.approve": "Approve an organization or return it for changes",
    "tenants.suspend": "Suspend and reactivate an organization",
    "tenants.archive": "Archive an organization",
    "tenants.invite": "Invite an organization to register",
    "modules.manage": "Turn modules on and off for an organization",
    "alerts.read": "See notifications",
    "alerts.manage": "Acknowledge notifications",
    "billing.read": "See plans, subscriptions, and invoices",
    "billing.manage": "Edit plans, set or cancel a subscription, retry and settle charges",
    "audit.read": "Read the audit log",
}

ROLE_LABELS: dict[str, tuple[str, str]] = {
    "Staff": ("Staff", "Every staff account has this. It can look but not change."),
    "Staff.Support": ("Support", "Helps customers. Read only for now."),
    "Staff.Billing": (
        "Billing",
        "Manages plans, subscriptions, and payments. Read only elsewhere.",
    ),
    "Staff.Admin": ("Admin", "Reviews, approves, and manages organizations."),
    "Staff.SuperAdmin": ("Super admin", "Everything an admin can do, and archiving."),
}


def permissions_of(principal: Principal) -> frozenset[Permission]:
    if principal.kind != "staff":
        return frozenset()
    granted: set[Permission] = set()
    for role in principal.roles:
        granted |= ROLE_PERMISSIONS.get(role, frozenset())
    return frozenset(granted)


def require_permission(principal: Principal, permission: Permission) -> None:
    if permission not in permissions_of(principal):
        raise PermissionDeniedError("your staff role does not allow this")
