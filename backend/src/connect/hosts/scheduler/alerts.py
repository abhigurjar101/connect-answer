"""Runs every alert check and brings the staff alerts in line with what they find."""

from datetime import datetime, timedelta

from sqlalchemy.orm import Session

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


def collect_findings(session: Session, *, now: datetime) -> list[Finding]:
    return [
        *failed_deliveries(session),
        *stalled_deliveries(session, waiting_since=now - STALLED_AFTER),
        *unprotected_tables(session),
        *waiting_approvals(session, asked_before=now - APPROVAL_OVERDUE_AFTER),
        *expired_invitations(session, now=now),
        *repeated_sign_in_failures(
            session,
            since=now - SIGN_IN_WINDOW,
            per_account=SIGN_IN_FAILURES_PER_ACCOUNT,
            per_address=SIGN_IN_FAILURES_PER_ADDRESS,
        ),
        *uncertain_charges(session, started_before=now - CHARGE_STUCK_AFTER),
        *past_due_subscriptions(session),
        *trials_ending_without_card(session, ending_before=now + TRIAL_WARNING),
    ]


def run_alert_checks(session: Session, *, now: datetime) -> Outcome:
    """Sets the staff session kind. The caller commits."""
    apply_session_context(session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset())
    return reconcile(
        SqlAlertStore(session),
        rules=RULES,
        findings=collect_findings(session, now=now),
        now=now,
    )
