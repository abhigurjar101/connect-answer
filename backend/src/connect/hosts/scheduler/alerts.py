"""Runs every alert check and brings the staff alerts in line with what they find."""

from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.infrastructure.alert_checks import repeated_sign_in_failures
from connect.modules.plans.infrastructure.alert_checks import (
    past_due_subscriptions,
    trials_ending_without_card,
    uncertain_charges,
)
from connect.modules.tenants.infrastructure.alert_checks import (
    expired_invitations,
    waiting_approvals,
)
from connect.platform.alerts.alerts import RULES, Finding, Outcome, reconcile
from connect.platform.alerts.checks import (
    failed_deliveries,
    stalled_deliveries,
    unprotected_tables,
)
from connect.platform.alerts.store import SqlAlertStore
from connect.platform.tenancy.context import apply_session_context

# How long before each condition counts as a problem.
STALLED_AFTER = timedelta(minutes=15)
APPROVAL_OVERDUE_AFTER = timedelta(hours=48)
SIGN_IN_WINDOW = timedelta(hours=1)
SIGN_IN_FAILURES_PER_ACCOUNT = 10
SIGN_IN_FAILURES_PER_ADDRESS = 20
CHARGE_STUCK_AFTER = timedelta(minutes=15)
TRIAL_WARNING = timedelta(days=3)

# The tenant registry's own tables (blueprint 16 §3). They name a tenant but hold none of its
# data, only staff and the worker use them, and they have no row-level security by design.
REGISTRY_TABLES = frozenset({"tenant_host", "tenant_operation", "tenant_lifecycle_event"})


async def protection_findings(session: AsyncSession) -> list[Finding]:
    """Control-plane tables that should keep tenants apart but do not, and a role that can
    bypass row-level security. Tenant databases hold one tenant each and are not checked."""
    return [
        finding
        for finding in await unprotected_tables(session)
        if finding.key.removeprefix("table:") not in REGISTRY_TABLES
    ]


async def collect_findings(session: AsyncSession, *, now: datetime) -> list[Finding]:
    return [
        *await failed_deliveries(session),
        *await stalled_deliveries(session, waiting_since=now - STALLED_AFTER),
        *await protection_findings(session),
        *await waiting_approvals(session, asked_before=now - APPROVAL_OVERDUE_AFTER),
        *await expired_invitations(session, now=now),
        *await repeated_sign_in_failures(
            session,
            since=now - SIGN_IN_WINDOW,
            per_account=SIGN_IN_FAILURES_PER_ACCOUNT,
            per_address=SIGN_IN_FAILURES_PER_ADDRESS,
        ),
        *await uncertain_charges(session, started_before=now - CHARGE_STUCK_AFTER),
        *await past_due_subscriptions(session),
        *await trials_ending_without_card(session, ending_before=now + TRIAL_WARNING),
    ]


async def run_alert_checks(session: AsyncSession, *, now: datetime) -> Outcome:
    """Sets the staff session kind. The caller commits."""
    await apply_session_context(
        session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    return await reconcile(
        SqlAlertStore(session),
        rules=RULES,
        findings=await collect_findings(session, now=now),
        now=now,
    )
