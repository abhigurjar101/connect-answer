"""Checks on sign-in for staff alerts."""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.application.services import LOGIN_FAILED
from connect.modules.identity.infrastructure.models import AuthEventRow
from connect.platform.alerts.alerts import Finding


async def repeated_sign_in_failures(
    session: AsyncSession, *, since: datetime, per_account: int, per_address: int
) -> list[Finding]:
    """One account or one network address failing to sign in again and again.

    The log stores hashes, never the email or the address, so the alert cannot name them.
    """
    findings: list[Finding] = []
    for column, threshold, what in (
        (AuthEventRow.subject_hash, per_account, "account"),
        (AuthEventRow.client_hash, per_address, "address"),
    ):
        rows = await session.execute(
            select(column, func.count().label("failures"))
            .where(
                AuthEventRow.event_type == LOGIN_FAILED,
                AuthEventRow.occurred_at >= since,
                column != "",
            )
            .group_by(column)
            .having(func.count() >= threshold)
        )
        findings.extend(
            Finding(
                rule="signin.repeated_failures",
                key=f"{what}:{value[:16]}",
                severity="warning",
                title=f"Repeated failed sign-ins on one {what}",
                detail=f"{failures} failed sign-ins on one {what} since {since:%H:%M} UTC. "
                "Sign-in is throttled, so this may be someone guessing passwords.",
            )
            for value, failures in rows
        )
    return findings
