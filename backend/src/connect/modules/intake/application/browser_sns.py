"""Same or Similar through the browser worker, with the client's approved browser agent.

For a Medicare member the patient's state picks the contractor (`domain/
medicare_jurisdiction.py`): Noridian for jurisdictions A and D, CGS (myCGS) for B and C.
The client's approved, switched-on Same or Similar agent for that portal runs with the
client's own login, once for each HCPCS code on the order, in one sign-in. Each result
row (HCPCS, date of service, supplier) goes into the answer's words.

Errors are the runner's: a refused sign-in or no login is `NotConnected` (a "Needs you"
item); a changed screen or a slow page is `OutsideSystemError` (tried again later). A
result after a save cannot be unknown here: a Same or Similar agent only reads (approval
refuses one with a step marked writes, and this adapter checks again).

Not Medicare, no agent, or no login: the fallback answers when there is one (the
simulator on a developer's machine); otherwise `NotConnected`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import datetime
from uuid import UUID

import structlog

from connect.integrations.ports import (
    NoAnswer,
    NotConnected,
    OutsideSystemError,
    SameOrSimilarAnswer,
    SameOrSimilarCheck,
)
from connect.modules.intake.application.browser_agents import AgentResult, BrowserAgentDesk
from connect.modules.intake.domain.browser_agents import AgentRun
from connect.modules.intake.domain.connections import switched_off
from connect.modules.intake.domain.medicare_jurisdiction import (
    CONTRACTOR_LABEL,
    contractor_of,
    jurisdiction_of,
)

_log = structlog.get_logger()

Desks = Callable[[UUID], AbstractAsyncContextManager[BrowserAgentDesk]]
"""Opens one client's browser agent desk on its own database session, and keeps (commits)
what was written when it closes."""


def portal_date(iso: str) -> str:
    """YYYY-MM-DD as the Medicare portals take a date (MM/DD/YYYY). Anything else as it is."""
    try:
        return datetime.strptime(iso.strip(), "%Y-%m-%d").strftime("%m/%d/%Y")
    except ValueError:
        return iso.strip()


def iso_date(text: str) -> str:
    for pattern in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y"):
        try:
            return datetime.strptime(text.strip(), pattern).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return text.strip()


def answer_of(result: AgentResult, portal: str, run: AgentRun | None = None) -> SameOrSimilarAnswer:
    """The answer from a run that went through: each row with a code is a claim on record."""
    claims: list[str] = []
    left_out = 0
    for task in result.tasks:
        left_out += task.rows_left_out
        for row in task.rows:
            code = row.get("row.hcpcs", "").strip().upper()
            if not code:
                continue
            words = code
            served = iso_date(row.get("row.date_of_service", ""))
            if served:
                words += f" on {served}"
            supplier = " ".join(row.get("row.supplier", "").split())
            if supplier:
                words += f" by {supplier[:80]}"
            if words not in claims:
                claims.append(words)
    reference = f"{portal} run {str(run.id)[:8]}" if run is not None else portal
    if not claims and not left_out:
        return SameOrSimilarAnswer(False, f"{portal}: none found.", reference, portal)
    detail = f"{portal} shows: " + "; ".join(claims) if claims else f"{portal} shows claims"
    if left_out:
        detail += f". {left_out} more row{'s' if left_out != 1 else ''} not read: look there."
    return SameOrSimilarAnswer(True, detail[:1000], reference, portal)


class BrowserSameOrSimilar:
    """`SameOrSimilarCheck` and `ClientSameOrSimilar` with the client's browser agent."""

    def __init__(self, desks: Desks, *, fallback: SameOrSimilarCheck | None = None) -> None:
        self._desks = desks
        self._fallback = fallback

    def lookup(
        self, *, payer_id: str, member_id: str, birth_date: str, hcpcs: Sequence[str]
    ) -> SameOrSimilarAnswer:
        """Without the client the browser worker cannot sign in: only the fallback can
        answer."""
        if self._fallback is not None:
            return self._fallback.lookup(
                payer_id=payer_id, member_id=member_id, birth_date=birth_date, hcpcs=hcpcs
            )
        raise NotConnected("The Same or Similar check needs the client's portal login.")

    async def _fall_back(
        self, why: str, payer_id: str, member_id: str, birth_date: str, hcpcs: Sequence[str]
    ) -> SameOrSimilarAnswer:
        if self._fallback is None:
            raise NotConnected(why)
        return await asyncio.to_thread(
            self._fallback.lookup,
            payer_id=payer_id,
            member_id=member_id,
            birth_date=birth_date,
            hcpcs=hcpcs,
        )

    async def lookup_for(
        self,
        *,
        tenant_id: UUID,
        case_id: UUID | None,
        medicare: bool,
        state: str,
        first_name: str,
        last_name: str,
        payer_id: str,
        member_id: str,
        birth_date: str,
        hcpcs: Sequence[str],
    ) -> SameOrSimilarAnswer:
        codes = [code.strip().upper() for code in hcpcs if code.strip()]
        codes = list(dict.fromkeys(codes))
        if not medicare:
            return await self._fall_back(
                "Same or Similar through a portal is set up for Medicare members only. "
                "Check with the payer.",
                payer_id,
                member_id,
                birth_date,
                codes,
            )
        contractor = contractor_of(state)
        if contractor is None:
            raise NotConnected(
                "The patient's state is needed to choose the Medicare contractor (myCGS or "
                "Noridian). Add the state, then try again."
            )
        label = CONTRACTOR_LABEL[contractor]
        if not codes:
            return SameOrSimilarAnswer(False, "No HCPCS code on the order to check.")
        async with self._desks(tenant_id) as desk:
            if not await desk.site_on(tenant_id, contractor):
                # Switched off on Connections: no robot and no stand-in answers; a person
                # checks and records the result by hand.
                raise NotConnected(
                    f"{switched_off(contractor)} Check Same or Similar on the website and "
                    "record the result by hand."
                )
            agent = await desk.runnable_for(tenant_id, "same_or_similar", contractor)
            if agent is None or not desk.has_login(tenant_id, agent.login_portal):
                why = (
                    f"No approved, switched-on Same or Similar agent for {label}."
                    if agent is None
                    else f"No login for {label} is kept for this client."
                )
                return await self._fall_back(why, payer_id, member_id, birth_date, codes)
            if agent.writes_data:
                raise OutsideSystemError(
                    "The Same or Similar agent has a step that saves. It must only read."
                )
            base = {
                "member.mbi": member_id.strip().upper(),
                "member.first_name": first_name.strip(),
                "member.last_name": last_name.strip(),
                "member.birth_date": portal_date(birth_date),
                "member.birth_date_iso": iso_date(birth_date),
            }
            tasks = [
                {
                    name: value
                    for name, value in {**base, "hcpcs": code}.items()
                    if name in agent.inputs
                }
                for code in codes
            ]
            _log.info(
                "same_similar.browser",
                jurisdiction=jurisdiction_of(state),
                portal=contractor,
                codes=len(codes),
            )
            run, _outputs, result = await desk.run(
                agent,
                tenant_id,
                base_url=agent.start_url,
                tasks=tasks,
                trigger="case_step",
                case_id=case_id,
            )
        if result.outcome != "done":
            if result.failure == "not_connected":
                raise NotConnected(result.problem)
            if result.failure == "unknown":
                # Cannot happen for an agent that only reads; kept exact to the runner.
                raise NoAnswer(result.problem)
            raise OutsideSystemError(result.problem)
        return answer_of(result, label, run)
