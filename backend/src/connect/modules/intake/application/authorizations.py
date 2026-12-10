"""What a client's people see and do about an order's prior authorizations: every
authorization with its log, recording a submission or a call by hand, checking the status
now, and downloading the packet."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.engine import Engine
from connect.modules.intake.application.ports import Store
from connect.modules.intake.domain.auth_progress import (
    DocumentChecklist,
    Timeline,
    document_checklist,
    timelines,
)
from connect.modules.intake.domain.authorization import (
    WAITING,
    AuthChannel,
    AuthLogLine,
    Authorization,
    CallRecord,
    PacketSource,
    SubmissionDetails,
    channel_of,
    current,
    newest_approved,
    required_kinds,
)
from connect.modules.intake.domain.case import Case, NeedsYou
from connect.modules.intake.domain.contact_hours import zone
from connect.modules.intake.domain.orders import DocumentKind, Order
from connect.modules.intake.domain.rules import FeeLine, Payer
from connect.platform.common.errors import NotFoundError
from connect.platform.common.time import utcnow


@dataclass(frozen=True, slots=True)
class AuthorizationView:
    case: Case
    authorizations: tuple[Authorization, ...]
    """Newest first."""
    log: tuple[AuthLogLine, ...]
    """Newest first."""
    payer: Payer | None
    method: AuthChannel | None
    """How the payer takes authorizations, from the payer list."""
    today: date
    """Today in the client's time zone, for the days left to appeal."""
    check_hours: int
    check_limit: int
    self_pay_allowed: bool
    item: NeedsYou | None
    """The open "Needs you" item of the authorization stage, with its answers."""
    order: Order | None = None
    checklist: DocumentChecklist | None = None
    """The documents the current request needs, as the packet finds them on the order."""
    fee_lines: tuple[FeeLine, ...] = ()
    """The client's fee schedule, for the "Is authorization required?" table."""

    @property
    def current(self) -> Authorization | None:
        return current(self.authorizations)

    @property
    def timelines(self) -> tuple[Timeline, ...]:
        """Each authorization's steps, the current one first. A payer's answer a person
        must read shows at the current one's decision, from when the person was asked."""
        now = self.current
        review = self.item if self.item and self.item.reason == "authorization_review" else None
        return timelines(
            self.authorizations,
            self.log,
            current_id=now.id if now else None,
            checklist=self.checklist,
            review_since=review.created_at if review else None,
        )

    @property
    def can_check(self) -> bool:
        auth = self.current
        return self.case.stage == "authorization" and auth is not None and auth.status in WAITING

    @property
    def can_renew(self) -> bool:
        """An approved authorization and no request open: a person may start a renewal."""
        auth = self.current
        return (
            self.case.state != "closed"
            and newest_approved(self.authorizations) is not None
            and (auth is None or not auth.open)
        )


class AuthorizationDesk:
    def __init__(
        self, store: Store, engine: Engine, *, now: Callable[[], datetime] = utcnow
    ) -> None:
        self._store = store
        self._engine = engine
        self._now = now

    async def view(self, tenant_id: UUID, case_id: UUID) -> AuthorizationView:
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("the Intake employee is not hired")
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        payer = next(
            (p for p in await self._engine.payers.all(tenant_id) if p.payer_id == case.payer_id),
            None,
        )
        auths = await self._engine.auths.for_case(tenant_id, case.id)
        items = await self._store.items(tenant_id, case_id=case.id)
        settings = agent.settings
        order = await self._store.get_order(tenant_id, case.order_id) if case.order_id else None
        return AuthorizationView(
            order=order,
            checklist=await self._checklist(case, order),
            fee_lines=tuple(await self._store.fee_lines(tenant_id)),
            case=case,
            authorizations=tuple(
                sorted(auths, key=lambda auth: (auth.created_at, str(auth.id)), reverse=True)
            ),
            log=tuple(await self._engine.auths.log_for_case(tenant_id, case.id)),
            payer=payer,
            method=channel_of(payer.route) if payer else None,
            today=self._now().astimezone(zone(settings.time_zone)).date(),
            check_hours=settings.auth_check_hours,
            check_limit=settings.auth_check_limit,
            self_pay_allowed=settings.self_pay_allowed,
            item=next((i for i in items if i.state == "open" and i.stage == "authorization"), None),
        )

    async def _checklist(self, case: Case, order: Order | None) -> DocumentChecklist:
        """The documents the packet carries, each with whether it is on the order. The
        documents are gathered as the engine's packet gathers them: the case's own, each
        naming its fax, and those of other faxes filed on the order."""
        sources = [PacketSource(d.fax_id or case.fax_id, (d,)) for d in case.documents]
        recorded = {d.fax_id for d in case.documents if d.fax_id is not None}
        if case.patient_id is not None and order is not None:
            for other in await self._store.cases_of_patient(case.tenant_id, case.patient_id):
                if (
                    other.id != case.id
                    and other.filed_on == order.id
                    and other.fax_id not in recorded
                ):
                    sources.append(PacketSource(other.fax_id, other.documents))
        named = [check.key for check in case.checks if check.kind == "document"]
        received: dict[UUID, datetime] = {}
        for fax_id in {source.fax_id for source in sources}:
            fax = await self._store.get_fax(case.tenant_id, fax_id)
            if fax is not None:
                received[fax_id] = fax.received_at
        signed = (order.signed_date if order else "") or case.value("signed_date")
        dated: dict[DocumentKind, str] = {"prescription": signed} if signed else {}
        return document_checklist(
            required_kinds(named), sources, rule_documents=named, dated=dated, received=received
        )

    async def record_call(
        self, tenant_id: UUID, actor: Actor, case_id: UUID, record: CallRecord
    ) -> AuthorizationView:
        await self._engine.record_call(tenant_id, case_id, record, by=actor.user_id)
        return await self.view(tenant_id, case_id)

    async def record_submission(
        self,
        tenant_id: UUID,
        actor: Actor,
        case_id: UUID,
        *,
        channel: str,
        submitted_at: datetime,
        reference: str,
        note: str = "",
        details: SubmissionDetails | None = None,
    ) -> AuthorizationView:
        await self._engine.record_submission(
            tenant_id,
            case_id,
            channel=channel,
            submitted_at=submitted_at,
            reference=reference,
            note=note,
            by=actor.user_id,
            details=details,
        )
        return await self.view(tenant_id, case_id)

    async def start_renewal(
        self, tenant_id: UUID, actor: Actor, case_id: UUID
    ) -> AuthorizationView:
        await self._engine.start_renewal(tenant_id, case_id, by=actor.user_id)
        return await self.view(tenant_id, case_id)

    async def check_now(self, tenant_id: UUID, case_id: UUID) -> AuthorizationView:
        await self._engine.check_now(tenant_id, case_id)
        return await self.view(tenant_id, case_id)

    async def packet(self, tenant_id: UUID, case_id: UUID) -> tuple[str, bytes]:
        return await self._engine.packet_for(tenant_id, case_id)
