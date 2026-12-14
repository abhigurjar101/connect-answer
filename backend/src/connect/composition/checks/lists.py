"""Wave 3 (master prompt v4 7): the knowledge library's published lists read by checks, the
payer prescription rules and the diagnosis mapping drafts. The wiring from `rules`',
`orders`' and Intake's ports to the knowledge library (the platform database), `contacts`,
`coverage` and Intake's own cases.

- `OrderListChecks`: the WOPD, prior authorization and competitive bidding checks on an order,
  at the level the Check Studio keeps (off by default; information or warning only), joined
  to the organization's custom checks through orders' `CustomChecks` port, so they are run on
  the move that completes an order and shown with the order's checks.
- `LibraryLists`: `rules`' `PublishedLists`, read through `knowledge.application.lists`.
- `IntakeOpenCases`: Intake's open cases per payer, for the switch's preview.
- `IntakeRxRequirements`: Intake's `RxRequirements` port: the payer's (and plan's) approved
  prescription rules when the organization's switch is on.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import date
from uuid import UUID

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.checks.sources import OrderCustomChecks
from connect.composition.orders.wiring import _NoLists  # pyright: ignore[reportPrivateUsage]
from connect.composition.rules.wiring import rule_service
from connect.modules.contacts.application.contacts import ContactService
from connect.modules.contacts.infrastructure.repository import SqlContactStore
from connect.modules.coverage.domain.policies import coverage_on
from connect.modules.coverage.infrastructure.records import SqlPolicyStore
from connect.modules.intake.infrastructure.models import IntakeCaseRow
from connect.modules.orders.domain.checks import Result
from connect.modules.orders.domain.orders import Order, OrderStatus
from connect.modules.rules.application.list_ports import PublishedList
from connect.modules.rules.application.lists import ListRulesService
from connect.modules.rules.domain.dx_mapping import ArticleCodes
from connect.modules.rules.domain.lists import (
    CBP_CHECK,
    LIST_BY_KEY,
    PA_CHECK,
    WOPD_CHECK,
    ListVerdict,
    judge_cbp,
    judge_pa,
    judge_wopd,
)
from connect.modules.rules.domain.studio import level_of
from connect.modules.rules.infrastructure.checks_repository import SqlStudioStore
from connect.modules.rules.infrastructure.lists_repository import SqlFeatureSwitches
from connect.platform.common.time import utcnow
from connect.platform.config.settings import load_settings
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import get_databases

log = structlog.get_logger(__name__)

ARTICLES = "cms_articles"


class LibraryLists:
    """`rules`' `PublishedLists`, and the order lookups, on the platform database."""

    def __init__(
        self, platform: Callable[[], AbstractAsyncContextManager[AsyncSession]] | None = None
    ) -> None:
        self._platform = platform

    def _open(self) -> AbstractAsyncContextManager[AsyncSession]:
        if self._platform is not None:
            return self._platform()
        return get_databases(load_settings()).platform()

    async def published(self, source: str) -> PublishedList | None:
        from connect.modules.knowledge.application.lists import published
        from connect.modules.knowledge.infrastructure.library_repository import SqlLibraryStore

        async with self._open() as platform:
            release = await published(SqlLibraryStore(platform), source)
        if release is None:
            return None
        return PublishedList(source, release.version, release.effective_from)

    async def articles(self, hcpcs: Sequence[str]) -> builtins.list[ArticleCodes] | None:
        from connect.modules.knowledge.application.lists import articles_naming
        from connect.modules.knowledge.infrastructure.library_repository import SqlLibraryStore

        async with self._open() as platform:
            found = await articles_naming(SqlLibraryStore(platform), ARTICLES, hcpcs)
        if found is None:
            return None
        release, items = found
        return [
            ArticleCodes(
                key=i.key,
                title=i.title,
                release=release.version,
                hcpcs=i.hcpcs,
                text=i.text,
                listed=tuple(str(c) for c in (i.body.get("icd10") or ()) if str(c).strip()),
            )
            for i in items
        ]

    async def listed(self, source: str, codes: Sequence[str], on: date) -> dict[str, str] | None:
        from connect.modules.knowledge.application.lists import listed_codes
        from connect.modules.knowledge.infrastructure.library_repository import SqlLibraryStore

        async with self._open() as platform:
            return await listed_codes(SqlLibraryStore(platform), source, codes, on)

    async def bidding(
        self, codes: Sequence[str], zip_code: str, on: date
    ) -> tuple[dict[str, str] | None, str | None]:
        from connect.modules.knowledge.application.lists import bidding_area, bidding_categories
        from connect.modules.knowledge.infrastructure.library_repository import SqlLibraryStore

        source = LIST_BY_KEY[CBP_CHECK].source
        async with self._open() as platform:
            store = SqlLibraryStore(platform)
            categories = await bidding_categories(store, source, codes, on)
            area = await bidding_area(store, source, zip_code, on) if categories else ""
        return categories, area


class OrderListChecks:
    """The list checks on an order, at their Studio level. Run on completing the order (or
    shown when every check is shown); never blocking."""

    def __init__(self, session: AsyncSession, lists: LibraryLists | None = None) -> None:
        self._session = session
        self._lists = lists or LibraryLists()

    async def _zip(self, order: Order) -> str:
        person = await ContactService(SqlContactStore(self._session), _NoLists()).get(
            order.tenant_id, order.contact_id
        )
        return person.zip.strip()[:5] if person is not None else ""

    async def _verdict(self, key: str, order: Order, on: date) -> ListVerdict:
        codes = [i.code for i in order.items if i.code]
        check = LIST_BY_KEY[key]
        if key == WOPD_CHECK:
            return judge_wopd(codes, await self._lists.listed(check.source, codes, on))
        if key == PA_CHECK:
            listed = await self._lists.listed(check.source, codes, on)
            return judge_pa([(i.code, i.authorization_required) for i in order.items], listed)
        zip_code = await self._zip(order)
        categories, area = await self._lists.bidding(codes, zip_code, on)
        return judge_cbp(codes, zip_code, categories, area)

    async def results(self, order: Order, status: OrderStatus | None) -> tuple[Result, ...]:
        if status not in (None, "done") or order.self_pay or not order.items:
            return ()
        levels = await SqlStudioStore(self._session).levels(order.tenant_id)
        on = utcnow().date()
        found: list[Result] = []
        for key, check in LIST_BY_KEY.items():
            level = level_of(key, levels)
            if level not in ("information", "warning"):
                continue
            try:
                verdict = await self._verdict(key, order, on)
            except Exception:  # The library cannot be read: not checked, never passed.
                log.warning("checks.list_unreadable", check=key, order_id=str(order.id))
                verdict = ListVerdict("skipped", "not checked: the library could not be read")
            found.append(
                Result(
                    key=f"list.{key}",
                    label=check.label,
                    severity="warning" if level == "warning" else "information",
                    state=verdict.state,
                    detail=verdict.detail,
                )
            )
        return tuple(found)


class OrderCustomAndListChecks:
    """orders' `CustomChecks`: the approved custom checks, then the list checks."""

    def __init__(self, session: AsyncSession) -> None:
        self._custom = OrderCustomChecks(session)
        self._lists = OrderListChecks(session)

    async def results(self, order: Order, status: OrderStatus | None) -> tuple[Result, ...]:
        return (
            *await self._custom.results(order, status),
            *await self._lists.results(order, status),
        )


class IntakeOpenCases:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def open_by_payer(self, tenant_id: UUID) -> dict[str, int]:
        rows = await self._session.execute(
            select(IntakeCaseRow.payer_id, func.count())
            .where(
                IntakeCaseRow.tenant_id == tenant_id,
                IntakeCaseRow.state.not_in(("done", "closed", "cancelled")),
                IntakeCaseRow.payer_id != "",
            )
            .group_by(IntakeCaseRow.payer_id)
        )
        return {str(payer): int(count) for payer, count in rows.tuples()}


def list_rules_service(session: AsyncSession) -> ListRulesService:
    store = SqlStudioStore(session)
    return ListRulesService(
        rule_service(session),
        levels=store,
        studio=store,
        switches=SqlFeatureSwitches(session),
        lists=LibraryLists(),
        cases=IntakeOpenCases(session),
        audit=SqlAuditLog(session),
    )


class IntakeRxRequirements:
    """Intake's `RxRequirements`: the approved prescription rules of the case's payer (and
    the plan number on the patient's primary policy), when the organization's switch is on."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def levels(
        self, tenant_id: UUID, payer_id: str, patient_id: UUID | None
    ) -> dict[str, str] | None:
        service = list_rules_service(self._session)
        if not payer_id or not (await service.rx_switch(tenant_id)).on:
            return None
        plan = ""
        if patient_id is not None:
            policies = await SqlPolicyStore(self._session).of_contact(tenant_id, patient_id)
            primary = coverage_on(policies, utcnow().date()).primary
            if primary is not None and primary.payer_id == payer_id:
                plan = primary.plan_number.strip().upper()
        return await service.rx_levels(tenant_id, payer_id, plan)
