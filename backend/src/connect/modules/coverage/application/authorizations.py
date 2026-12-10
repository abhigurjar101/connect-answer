"""The authorization use cases.

This service is the one place an authorization's status is written. Intake's employee
works an authorization through its `Authorizations` port, wired to this service: it moves
statuses with the domain's `move`, and `save` refuses any status the move table does not
allow from the one kept, so no caller can write a status directly. A person records a
decision on coverage's routes through `decide`, which writes the log line with it.

A renewal starts with the lines of the authorization it renews. Units are used through
`use_units`, which holds the line while it counts and refuses going over what was
approved.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from uuid import UUID, uuid4

from connect.modules.coverage.application.ports import AuthorizationStore, PayerStore
from connect.modules.coverage.domain.authorizations import (
    APPEAL_DAYS,
    AuthDetails,
    AuthLine,
    AuthLogLine,
    AuthOrder,
    AuthOrderHow,
    Authorization,
    AuthUse,
    AuthWarning,
    Communication,
    Decision,
    LineUsage,
    appeal_deadline,
    apply_details,
    carried_lines,
    check_move,
    check_period,
    check_service_day,
    clean_communication,
    clean_dates,
    clean_decision,
    clean_lines,
    current,
    move,
    outcome_words,
    setup_problem,
    usage,
    use_units,
    warnings,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_PAGE = 200


@dataclass(frozen=True, slots=True)
class AuthorizationView:
    authorization: Authorization
    lines: tuple[AuthLine, ...]
    log: tuple[AuthLogLine, ...]
    """Newest first."""
    warnings: tuple[AuthWarning, ...]
    orders: tuple[AuthOrder, ...] = ()
    """The other orders the authorization covers, beside its own."""
    uses: tuple[AuthUse, ...] = ()
    """Every use of its units, oldest first."""
    usage: tuple[LineUsage, ...] = ()
    """Each line's units by order and by period."""


@dataclass(frozen=True, slots=True)
class SetupCheck:
    """An order's authorizations against its setup day."""

    day: date
    ok: bool
    """An approved authorization of the order covers the setup day."""
    problems: tuple[tuple[Authorization, str], ...]
    """Each approved authorization of the order that does not cover it, and why."""


class AuthorizationService:
    def __init__(
        self,
        store: AuthorizationStore,
        payers: PayerStore,
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._payers = payers
        self._now = now
        self._new_id = new_id

    # ---- what the asking module (Intake) uses ------------------------------------------

    async def for_case(self, tenant_id: UUID, case_id: UUID) -> list[Authorization]:
        """Every authorization asked for by this work item, oldest first."""
        return await self._store.for_case(tenant_id, case_id)

    async def approved(self, tenant_id: UUID) -> list[Authorization]:
        """Every approved authorization with an end date, for the compliance monitor."""
        return await self._store.approved(tenant_id)

    async def save(self, authorization: Authorization) -> None:
        """Add an authorization or change one kept. A status the move table does not allow
        from the kept one is refused. A new renewal starts with the lines of the approval
        it renews."""
        before = await self._store.get(authorization.tenant_id, authorization.id)
        if before is not None and before.status != authorization.status:
            check_move(before.status, authorization.status)
        await self._store.save(authorization)
        if before is None and authorization.kind == "renewal" and authorization.linked_to:
            earlier = await self._store.lines(authorization.tenant_id, authorization.linked_to)
            if earlier:
                await self._store.save_lines(
                    authorization.tenant_id,
                    authorization.id,
                    carried_lines(authorization, earlier, iter(self._new_id, None)),
                )

    async def add_log(self, line: AuthLogLine) -> None:
        await self._store.add_log(line)

    async def log_for_case(self, tenant_id: UUID, case_id: UUID) -> list[AuthLogLine]:
        return await self._store.log_for_case(tenant_id, case_id)

    # ---- what a person does on coverage's routes ----------------------------------------

    async def existing(self, tenant_id: UUID, authorization_id: UUID) -> Authorization:
        found = await self._store.get(tenant_id, authorization_id)
        if found is None:
            raise NotFoundError("that authorization is not in your records")
        return found

    async def page(
        self,
        tenant_id: UUID,
        *,
        order_id: UUID | None = None,
        status: str = "",
        number: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Authorization], int]:
        return await self._store.page(
            tenant_id,
            order_id=order_id,
            status=status.strip(),
            number=number.strip(),
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def view(
        self, tenant_id: UUID, authorization_id: UUID, *, today: date | None = None
    ) -> AuthorizationView:
        auth = await self.existing(tenant_id, authorization_id)
        lines = await self._store.lines(tenant_id, auth.id)
        uses = await self._store.uses(tenant_id, auth.id)
        return AuthorizationView(
            authorization=auth,
            lines=tuple(lines),
            log=tuple(await self._store.log_of(tenant_id, auth.id)),
            warnings=warnings(auth, lines, today or self._now().date()),
            orders=tuple(await self._store.orders(tenant_id, auth.id)),
            uses=tuple(uses),
            usage=usage(lines, uses),
        )

    async def _log(
        self, auth: Authorization, by: UUID | None, result: str, *, note: str = ""
    ) -> None:
        await self._store.add_log(
            AuthLogLine(
                id=self._new_id(),
                tenant_id=auth.tenant_id,
                case_id=auth.case_id,
                authorization_id=auth.id,
                at=self._now(),
                channel=auth.channel,
                action="recorded",
                result=result,
                status=auth.status,
                reference=auth.reference,
                by=by,
                note=note,
            )
        )

    async def add(
        self,
        tenant_id: UUID,
        by: UUID,
        authorization: Authorization,
        lines: Sequence[AuthLine] = (),
        *,
        legacy_id: str | None = None,
    ) -> AuthorizationView:
        """A person adds an authorization for an order, as a draft, with its billing codes.
        With a `legacy_id` the data loader added it."""
        payer = await self._payers.get(tenant_id, authorization.payer_id.strip())
        if payer is None:
            raise NotFoundError("that payer is not in your payers")
        if authorization.linked_to is not None:
            await self.existing(tenant_id, authorization.linked_to)
        now = self._now()
        starts, ends = clean_dates(authorization.starts, authorization.ends)
        auth = replace(
            authorization,
            id=self._new_id(),
            tenant_id=tenant_id,
            payer_id=payer.payer_id,
            payer_name=payer.name,
            status="drafted",
            created_at=now,
            updated_at=now,
            starts=starts,
            ends=ends,
            reference=authorization.reference.strip()[:80],
            number=authorization.number.strip()[:80],
            checks=0,
            next_check=None,
            source="legacy" if legacy_id else "person",
            legacy_id=legacy_id or None,
        )
        await self._store.save(auth)
        await self._store.save_lines(tenant_id, auth.id, self._new_lines(auth, lines, ()))
        await self._log(auth, by, "Added by a person.")
        return await self.view(tenant_id, auth.id)

    def _new_lines(
        self, auth: Authorization, lines: Sequence[AuthLine], kept: Sequence[AuthLine]
    ) -> list[AuthLine]:
        """The lines as a person sent them. A code already on the authorization keeps its
        id, its used units and where it was carried from."""
        by_code = {line.hcpcs: line for line in kept}
        cleaned = clean_lines(lines)
        result: list[AuthLine] = []
        for line in cleaned:
            old = by_code.get(line.hcpcs)
            result.append(
                AuthLine(
                    id=old.id if old else self._new_id(),
                    tenant_id=auth.tenant_id,
                    authorization_id=auth.id,
                    hcpcs=line.hcpcs,
                    units_approved=line.units_approved,
                    units_used=old.units_used if old else 0,
                    carried_from=old.carried_from if old else None,
                    source=old.source if old else "person",
                    legacy_id=old.legacy_id if old else None,
                    period=line.period,
                    units_per_period=line.units_per_period,
                )
            )
        sent = {line.hcpcs for line in cleaned}
        for old in kept:
            if old.hcpcs not in sent and old.units_used > 0:
                raise ConflictError(
                    f"{old.hcpcs} has units used on it and cannot be taken off the authorization"
                )
        return result

    async def change(
        self,
        tenant_id: UUID,
        by: UUID,
        authorization_id: UUID,
        changes: Authorization,
        details: AuthDetails | None = None,
    ) -> AuthorizationView:
        """A person changes an authorization's reference, number, dates and units, and the
        working details given (who works it, services, who authorized it, comments). Its
        status changes only through `decide`."""
        before = await self.existing(tenant_id, authorization_id)
        starts, ends = clean_dates(changes.starts, changes.ends)
        if changes.units is not None and not 0 < changes.units <= 99999:
            raise ValidationError("approved units must be between 1 and 99999")
        after = replace(
            before,
            reference=changes.reference.strip()[:80],
            number=changes.number.strip()[:80],
            starts=starts,
            ends=ends,
            units=changes.units,
            updated_at=self._now(),
        )
        if details is not None:
            after = apply_details(after, details)
        await self._store.save(after)
        await self._log(after, by, "Changed by a person.")
        return await self.view(tenant_id, after.id)

    async def set_lines(
        self, tenant_id: UUID, by: UUID, authorization_id: UUID, lines: Sequence[AuthLine]
    ) -> AuthorizationView:
        auth = await self.existing(tenant_id, authorization_id)
        kept = await self._store.lines(tenant_id, auth.id)
        await self._store.save_lines(tenant_id, auth.id, self._new_lines(auth, lines, kept))
        await self._log(auth, by, "Billing codes changed by a person.")
        return await self.view(tenant_id, auth.id)

    async def decide(
        self, tenant_id: UUID, by: UUID, authorization_id: UUID, decision: Decision
    ) -> AuthorizationView:
        """A person records a status: what the payer said, or that the request was sent or
        cancelled. The move must be one the table allows; the log keeps it."""
        before = await self.existing(tenant_id, authorization_id)
        decision = clean_decision(decision)
        now = self._now()
        status = decision.status
        changes: dict[str, object] = {}
        if decision.reference:
            changes["reference"] = decision.reference
        if status in ("submitted", "pending") and before.submitted_at is None:
            changes["submitted_at"] = now
        if status in ("approved", "denied"):
            changes["decided_on"] = decision.decided_on or now.date().isoformat()
        if status == "approved":
            changes.update(
                number=decision.number,
                starts=decision.starts,
                ends=decision.ends,
                units=decision.units,
            )
        if status == "denied":
            payer = await self._payers.get(tenant_id, before.payer_id)
            days = payer.appeal_days if payer else APPEAL_DAYS
            decided = date.fromisoformat(str(changes["decided_on"]))
            changes.update(
                denial_reason=decision.reason,
                appeal_by=appeal_deadline(decided, days).isoformat(),
            )
        if status == "more_info":
            changes["asked_for"] = decision.asked_for
        after = move(before, status, now, **changes)
        await self._store.save(after)
        words = outcome_words(status, number=after.number, ends=after.ends)
        await self._log(after, by, words, note=decision.note)
        if status == "approved" and after.kind == "renewal" and after.linked_to is not None:
            await self._supersede(after, by)
        return await self.view(tenant_id, after.id)

    async def _supersede(self, renewal: Authorization, by: UUID | None) -> None:
        """A renewal was approved: the approval it renews is cancelled and marks the
        renewal that replaced it, as the existing product cancels a superseded one. Its
        used units stay on it."""
        assert renewal.linked_to is not None
        earlier = await self._store.get(renewal.tenant_id, renewal.linked_to)
        if earlier is None or earlier.status != "approved":
            return
        after = move(earlier, "cancelled", self._now(), superseded_by=renewal.id)
        await self._store.save(after)
        label = renewal.number or "without a number"
        await self._log(after, by, f"Superseded by renewal {label}; cancelled.")

    # ---- more orders on one authorization ------------------------------------------------

    async def order_ids(self, tenant_id: UUID, authorization_id: UUID) -> list[UUID]:
        """The authorization's own order and every order linked to it."""
        auth = await self.existing(tenant_id, authorization_id)
        linked = await self._store.orders(tenant_id, auth.id)
        return [auth.order_id, *(link.order_id for link in linked)]

    async def link_order(
        self,
        tenant_id: UUID,
        by: UUID | None,
        authorization_id: UUID,
        order_id: UUID,
        *,
        how: AuthOrderHow = "linked",
    ) -> AuthorizationView:
        """One authorization on several orders: another order is covered by it too. A
        cancelled or denied authorization is not linked."""
        auth = await self.existing(tenant_id, authorization_id)
        if auth.status in ("cancelled", "denied"):
            raise ConflictError("a cancelled or denied authorization does not cover an order")
        if order_id in await self.order_ids(tenant_id, auth.id):
            raise ConflictError("that order is already on this authorization")
        if how == "carried":
            if auth.status != "approved":
                raise ConflictError("only an approved authorization is carried forward")
            if auth.ends and auth.ends < self._now().date().isoformat():
                raise ConflictError("this authorization has ended; renew it instead")
        await self._store.link_order(AuthOrder(tenant_id, auth.id, order_id, how, self._now(), by))
        words = (
            "Carried forward to another order."
            if how == "carried"
            else "Another order linked to this authorization."
        )
        await self._log(auth, by, words)
        return await self.view(tenant_id, auth.id)

    async def unlink_order(
        self, tenant_id: UUID, by: UUID | None, authorization_id: UUID, order_id: UUID
    ) -> AuthorizationView:
        """An order linked by mistake is taken off. The authorization's own order stays,
        and so does an order units were used for."""
        auth = await self.existing(tenant_id, authorization_id)
        if order_id == auth.order_id:
            raise ConflictError("the authorization's own order cannot be taken off")
        linked = await self._store.orders(tenant_id, auth.id)
        if not any(link.order_id == order_id for link in linked):
            raise NotFoundError("that order is not linked to this authorization")
        uses = await self._store.uses(tenant_id, auth.id)
        if sum(use.units for use in uses if use.order_id == order_id) != 0:
            raise ConflictError(
                "units were used for that order; give them back before taking it off"
            )
        await self._store.unlink_order(tenant_id, auth.id, order_id)
        await self._log(auth, by, "An order was taken off this authorization.")
        return await self.view(tenant_id, auth.id)

    # ---- the setup day --------------------------------------------------------------------

    async def setup_check(self, tenant_id: UUID, order_id: UUID, day: date) -> SetupCheck:
        """Whether an approved authorization of the order (its own or linked) covers the
        order's setup day, and why each other approved one does not. An order with no
        approved authorization is not ok and has no problems listed."""
        found, _total = await self._store.page(tenant_id, order_id=order_id, limit=MAX_PAGE)
        approved = [auth for auth in found if auth.status == "approved"]
        ok = any(auth.covers(day) for auth in approved)
        problems = tuple(
            (auth, problem) for auth in approved if (problem := setup_problem(auth, day))
        )
        return SetupCheck(day=day, ok=ok, problems=() if ok else problems)

    # ---- the communication log -------------------------------------------------------------

    async def communicate(
        self, tenant_id: UUID, by: UUID, authorization_id: UUID, record: Communication
    ) -> AuthorizationView:
        """A person records what was sent or received, how and when, a call or a note."""
        auth = await self.existing(tenant_id, authorization_id)
        record = clean_communication(record, self._now())
        await self._store.add_log(
            AuthLogLine(
                id=self._new_id(),
                tenant_id=tenant_id,
                case_id=auth.case_id,
                authorization_id=auth.id,
                at=record.at,
                channel=record.channel,
                action=record.action,
                result=record.what,
                status=None,
                reference=record.reference,
                contact=record.contact,
                by=by,
                note=record.note,
            )
        )
        return await self.view(tenant_id, auth.id)

    async def renew(self, tenant_id: UUID, by: UUID, authorization_id: UUID) -> AuthorizationView:
        """A renewal of an approval, as a draft with its billing codes. Refused while
        another request for the order is still being worked."""
        earlier = await self.existing(tenant_id, authorization_id)
        if earlier.status != "approved":
            raise ConflictError("only an approved authorization is renewed")
        order_auths, _total = await self._store.page(
            tenant_id, order_id=earlier.order_id, limit=MAX_PAGE
        )
        working = current(order_auths)
        if working is not None and working.open:
            raise ConflictError("a request for this order is still being worked")
        now = self._now()
        renewal = Authorization(
            id=self._new_id(),
            tenant_id=tenant_id,
            case_id=earlier.case_id,
            order_id=earlier.order_id,
            kind="renewal",
            payer_id=earlier.payer_id,
            payer_name=earlier.payer_name,
            channel=earlier.channel,
            status="drafted",
            created_at=now,
            updated_at=now,
            linked_to=earlier.id,
            source="person",
        )
        await self.save(renewal)
        await self._log(renewal, by, "Renewal started by a person.")
        return await self.view(tenant_id, renewal.id)

    async def use_units(
        self,
        tenant_id: UUID,
        by: UUID,
        authorization_id: UUID,
        hcpcs: str,
        units: int,
        *,
        order_id: UUID | None = None,
        service_date: str = "",
    ) -> AuthorizationView:
        """Units of one billing code used (or, negative, given back), for one of its orders
        and a date of service when given. Going over what was approved, or over what the
        period allows, is refused; a date of service outside the authorization's dates is
        refused."""
        auth = await self.existing(tenant_id, authorization_id)
        if order_id is not None and order_id not in await self.order_ids(tenant_id, auth.id):
            raise ConflictError("that order is not on this authorization; link it first")
        day: date | None = None
        if service_date.strip():
            try:
                day = date.fromisoformat(service_date.strip())
            except ValueError:
                raise ValidationError("the date of service is not a date (YYYY-MM-DD)") from None
        check_service_day(auth, day)
        code = hcpcs.strip().upper()
        line = next(
            (item for item in await self._store.lines(tenant_id, auth.id) if item.hcpcs == code),
            None,
        )
        if line is None:
            raise NotFoundError(f"{code or 'that code'} is not on this authorization")
        locked = await self._store.lock_line(tenant_id, line.id)
        if locked is None:
            raise NotFoundError(f"{code} is not on this authorization")
        used = use_units(auth, locked, units)
        uses = await self._store.uses(tenant_id, auth.id)
        check_period(locked, uses, units, day or self._now().date())
        if units < 0 and order_id is not None:
            given = sum(
                use.units for use in uses if use.line_id == locked.id and use.order_id == order_id
            )
            if given + units < 0:
                raise ValidationError("more units are given back than were used for that order")
        await self._store.save_line(used)
        await self._store.add_use(
            AuthUse(
                id=self._new_id(),
                tenant_id=tenant_id,
                authorization_id=auth.id,
                line_id=locked.id,
                hcpcs=locked.hcpcs,
                units=units,
                at=self._now(),
                by=by,
                order_id=order_id,
                service_date=day.isoformat() if day else "",
            )
        )

        what = "used" if units > 0 else "given back"
        count = abs(units)
        await self._log(auth, by, f"{count} unit{'s' if count != 1 else ''} of {code} {what}.")
        return await self.view(tenant_id, auth.id)
