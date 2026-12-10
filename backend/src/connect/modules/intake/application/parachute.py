"""Parachute Health through the browser worker: the client's "Parachute fax pull" agent.

The agent is the built-in template (`domain/browser_agents.py`, `parachute_fax_pull`),
added as a draft with PLACEHOLDER selectors. It runs only once a person recorded the real
screens, approved it and switched it on, with the client's own Parachute login from the
secret store. It reads the list of new referrals: each row's referral id, when it came and
who sent it.

The browser worker cannot download a file. When the approved agent takes one screenshot
for each row (a `screenshot` step among its row steps), that picture of the referral is the
order's document. Without it the order is counted as waiting and a person downloads it from
Parachute; it is never taken without a document.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from connect.integrations.ports import NotConnected, OutsideSystemError
from connect.modules.intake.application.browser_agents import AgentResult
from connect.modules.intake.application.browser_sns import Desks
from connect.modules.intake.application.ports import IncomingOrder, OrderBatch
from connect.modules.intake.domain.connections import PARACHUTE
from connect.platform.common.time import utcnow

PURPOSE = "fax_pull"
SYSTEM = "parachute"
NO_AGENT = (
    "No approved, switched-on Parachute fax pull agent. Record its screens and approve it "
    "under Setup, Browser agents."
)


def _when(text: str, default: datetime) -> datetime:
    """When a referral came, as the list shows it: ISO, or a US date and time (read as
    UTC). The pull's own time when it cannot be read."""
    value = text.strip()
    try:
        found = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return found if found.tzinfo else found.replace(tzinfo=UTC)
    except ValueError:
        pass
    for pattern in ("%m/%d/%Y %I:%M %p", "%m/%d/%Y %H:%M", "%m/%d/%Y"):
        try:
            return datetime.strptime(value, pattern).replace(tzinfo=UTC)
        except ValueError:
            continue
    return default


def row_pictures(result: AgentResult) -> list[bytes]:
    """The screenshots the row steps took, in order: one for each row when the agent takes
    one. Pictures after each step and of a failure are left out."""
    return [
        data
        for name, data in result.screenshots
        if name.startswith("row.") and not name.endswith((" (after)", ".failed"))
    ]


def orders_of(result: AgentResult, now: datetime) -> list[IncomingOrder]:
    rows = [row for task in result.tasks for row in task.rows]
    pictures = row_pictures(result)
    paired = len(pictures) == len(rows)
    found: list[IncomingOrder] = []
    for index, row in enumerate(rows):
        reference = " ".join(row.get("row.referral_id", "").split())
        if not reference:
            continue
        picture = pictures[index] if paired else b""
        found.append(
            IncomingOrder(
                reference=reference[:80],
                received_at=_when(row.get("row.received_at", ""), now),
                sender=" ".join(row.get("row.sender", "").split())[:200],
                document=picture,
                content_type="image/png" if picture else "",
                note=f"Pulled from {PARACHUTE} by the browser worker.",
            )
        )
    return found


class BrowserParachuteFeed:
    """`OrderFeed` with the client's approved Parachute fax pull agent."""

    def __init__(self, desks: Desks, *, now: Callable[[], datetime] = utcnow) -> None:
        self._desks = desks
        self._now = now

    async def pull(self, tenant_id: UUID, *, after: str, limit: int) -> OrderBatch:
        async with self._desks(tenant_id) as desk:
            agent = await desk.runnable_for(tenant_id, PURPOSE, SYSTEM)
            if agent is None:
                raise NotConnected(NO_AGENT)
            if not desk.has_login(tenant_id, agent.login_portal):
                raise NotConnected("No Parachute login is kept for this client.")
            if agent.writes_data:
                raise OutsideSystemError(
                    "The Parachute agent has a step that saves. It must only read."
                )
            _run, _outputs, result = await desk.run(
                agent, tenant_id, base_url=agent.start_url, tasks=[{}], trigger="case_step"
            )
        if result.outcome != "done":
            if result.failure == "not_connected":
                raise NotConnected(result.problem)
            raise OutsideSystemError(result.problem or "The Parachute pull did not finish.")
        # The list shows the new referrals: there is no cursor; Parachute's references keep
        # an order from being taken twice.
        return OrderBatch(tuple(orders_of(result, self._now())[: max(1, limit)]), after)
