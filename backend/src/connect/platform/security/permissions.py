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
    "ai_usage.read",
    "ai_usage.manage",
    "jobs.read",
    "jobs.manage",
    "apps.manage",
    "loader.read",
    "loader.manage",
    "integration_log.read",
]

_READ: frozenset[Permission] = frozenset(
    {
        "tenants.read",
        "alerts.read",
        "billing.read",
        "ai_usage.read",
        "jobs.read",
        "integration_log.read",
    }
)
_BILLING: frozenset[Permission] = frozenset(
    {
        "tenants.read",
        "alerts.read",
        "billing.read",
        "billing.manage",
        "ai_usage.read",
        "ai_usage.manage",
        "jobs.read",
        "integration_log.read",
    }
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
        "ai_usage.read",
        "ai_usage.manage",
        "jobs.read",
        "jobs.manage",
        "apps.manage",
        "loader.read",
        "loader.manage",
        "integration_log.read",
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
    "ai_usage.read": "See what AI employees used and cost, by organization and month",
    "ai_usage.manage": "Add model prices and set an organization's monthly AI limit",
    "jobs.read": "See scheduled jobs and their runs",
    "jobs.manage": "Run a job now and switch a job on or off for an organization",
    "apps.manage": "Set which phone app versions still work",
    "loader.read": "See staged loader batches and their reports",
    "loader.manage": (
        "Upload a client's records, see and fix staged rows, and load them into an organization"
    ),
    "integration_log.read": "See the log of calls to outside services, across organizations",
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
