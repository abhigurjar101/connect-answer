"""Runs every alert check and brings the staff alerts in line with what they find."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.ai.metering.application import UsageDesk
from connect.ai.metering.infrastructure import SqlUsageStore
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
from connect.platform.jobs import TenantPass, each_tenant
from connect.platform.persistence.databases import Databases
from connect.platform.tenancy.context import apply_session_context

# How long before each condition counts as a problem.
STALLED_AFTER = timedelta(minutes=15)
APPROVAL_OVERDUE_AFTER = timedelta(hours=48)
SIGN_IN_WINDOW = timedelta(hours=1)
SIGN_IN_FAILURES_PER_ACCOUNT = 10
SIGN_IN_FAILURES_PER_ADDRESS = 20
CHARGE_STUCK_AFTER = timedelta(minutes=15)
TRIAL_WARNING = timedelta(days=3)
# The one rule checked inside each organization's own database.
SIGN_IN_RULE = "signin.repeated_failures"
# The rules checked from the AI usage meter in the platform database.
AI_USAGE_RULES = ("ai_usage.near_limit", "ai_usage.at_limit")

# The tenant registry's own tables (blueprint 16 §3). They name a tenant but hold none of its
# data, only staff and the worker use them, and they have no row-level security by design.
# `pending_registration` (D34) is a sign-up before its organization exists: the registration
# flow writes it, the worker turns it into the owner's account and deletes it. The sign-in
# directory (D41) says which organizations an email or passkey hash belongs to, nothing more.
REGISTRY_TABLES = frozenset(
    {
        "tenant_host",
        "tenant_operation",
        "tenant_lifecycle_event",
        "pending_registration",
        "sign_in_directory",
        "passkey_directory",
    }
)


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
        *await uncertain_charges(session, started_before=now - CHARGE_STUCK_AFTER),
        *await past_due_subscriptions(session),
        *await trials_ending_without_card(session, ending_before=now + TRIAL_WARNING),
    ]


async def sign_in_findings(
    databases: Databases, tenants: list[UUID], *, now: datetime
) -> tuple[list[Finding], TenantPass]:
    """Repeated failed sign-ins, organization by organization: the attempts are recorded in
    each organization's own database (D30), and each finding names the organization's code
    from the registry. One that cannot be looked up, or whose database cannot be reached (or
    has none), is counted as failed in the pass, and the rest go on; the caller then leaves
    the sign-in alerts as they are this round."""
    findings: list[Finding] = []

    async def one(tenant_id: UUID) -> int:
        code = (await databases.registry.by_id(tenant_id)).code
        async with databases.tenant(tenant_id, role="worker", require_serving=False) as session:
            found = await repeated_sign_in_failures(
                session,
                since=now - SIGN_IN_WINDOW,
                per_account=SIGN_IN_FAILURES_PER_ACCOUNT,
                per_address=SIGN_IN_FAILURES_PER_ADDRESS,
            )
            await session.rollback()
        findings.extend(
            replace(item, key=f"{code}:{item.key}", title=f"{item.title} ({code})")
            for item in found
        )
        return len(found)

    organizations = await each_tenant(tenants, one, event="alerts.sign_in_check_failed")
    return findings, organizations


async def ai_usage_findings(databases: Databases, *, now: datetime) -> list[Finding]:
    """Organizations at 80% or more of their monthly AI limit this month. An alert opens
    once and resolves itself when the month turns or the limit is raised. It names the
    organization by id and the amounts only."""
    session = databases.platform()
    try:
        reports = await UsageDesk(SqlUsageStore(session), now=lambda: now).reports(
            now.date().replace(day=1)
        )
        await session.rollback()
    finally:
        await session.close()
    findings: list[Finding] = []
    for report in reports:
        if report.tenant_id is None or report.limit is None or report.state == "under":
            continue
        if report.state not in ("near", "reached"):
            continue
        reached = report.state == "reached"
        held = reached and report.limit.at_limit == "pause_new_work"
        findings.append(
            Finding(
                rule="ai_usage.at_limit" if reached else "ai_usage.near_limit",
                key=f"{report.tenant_id}:{report.month.isoformat()}",
                severity="warning",
                title="AI usage reached the monthly limit"
                if reached
                else "AI usage is at 80% of the monthly limit",
                detail=f"${report.cost:.2f} of ${report.limit.monthly_limit} this month."
                + (" New AI work is held." if held else " AI employees keep working."),
                tenant_id=report.tenant_id,
            )
        )
    return findings


async def run_alert_checks(
    session: AsyncSession,
    *,
    now: datetime,
    tenant_findings: Sequence[Finding] = (),
    unchecked: frozenset[str] = frozenset(),
) -> Outcome:
    """Sets the staff session kind. The caller commits. `tenant_findings` are the checks
    that ran inside organizations' own databases (see `sign_in_findings`). The rules in
    `unchecked` could not be checked everywhere this round: their alerts stay as they
    are."""
    await apply_session_context(
        session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    return await reconcile(
        SqlAlertStore(session),
        rules=[rule for rule in RULES if rule not in unchecked],
        findings=[*await collect_findings(session, now=now), *tenant_findings],
        now=now,
    )
