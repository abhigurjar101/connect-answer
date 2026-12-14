"""Resupply's `CoverageCheck` port: the coverage check before a resupply order is made.

The same eligibility checks every module uses (`coverage`, `composition/coverage/eligibility.py`):
one path to the payer, Availity where it is connected. Asked with the reason `before_delivery`, for
the cycle (`asked_for_type` "resupply_cycle"), with the service types of the items' codes worked out
by coverage's own rules. Coverage raises no "Needs you" item for it: resupply raises its own when
the order is held.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.coverage.eligibility import eligibility_services, outcome_of
from connect.modules.coverage.application.checks import CheckAsk, EligibilityChecks
from connect.modules.coverage.domain.verdict import OrderLine, service_types_for
from connect.modules.resupply.domain.release import CoverageAnswer
from connect.platform.common.errors import (
    ConflictError,
    IntegrationNotConfigured,
    NotFoundError,
    ValidationError,
)
from connect.platform.config.settings import Settings

RESUPPLY_CYCLE = "resupply_cycle"


class ResupplyEligibility:
    def __init__(self, checks: EligibilityChecks) -> None:
        self._checks = checks

    @property
    def connected(self) -> bool:
        return self._checks.connected

    async def check(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID,
        payer_id: str,
        codes: Sequence[str],
        cycle_id: UUID,
    ) -> CoverageAnswer:
        settings = await self._checks.settings(tenant_id)
        lines = [OrderLine(key=code, code=code) for code in codes]
        types = service_types_for(lines, settings.rules())
        try:
            asked = await self._checks.check_now(
                tenant_id,
                None,
                CheckAsk(
                    payer_id=payer_id,
                    contact_id=contact_id,
                    service_types=types,
                    asked_for_type=RESUPPLY_CYCLE,
                    asked_for_id=cycle_id,
                ),
                reason="before_delivery",
                raise_items=False,
            )
        except IntegrationNotConfigured:
            return CoverageAnswer("not_connected", payer_id=payer_id)
        except ValidationError, NotFoundError, ConflictError:
            return CoverageAnswer("failed", payer_id=payer_id)
        found = outcome_of(asked.check)
        check_id = asked.check.id
        if found.state == "answered" and found.answer is not None:
            active = found.answer.active
            return CoverageAnswer("active" if active else "inactive", payer_id, check_id)
        if found.state == "not_found":
            return CoverageAnswer("not_found", payer_id, check_id)
        if found.state == "pending":
            return CoverageAnswer("pending", payer_id, check_id)
        if found.state == "needs_person":
            return CoverageAnswer("needs_person", payer_id, check_id)
        return CoverageAnswer("failed", payer_id, check_id)


def resupply_eligibility(settings: Settings) -> Callable[[AsyncSession], ResupplyEligibility]:
    services = eligibility_services(settings)

    def build(session: AsyncSession) -> ResupplyEligibility:
        return ResupplyEligibility(services(session))

    return build
