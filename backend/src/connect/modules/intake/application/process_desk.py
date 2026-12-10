"""The client's processes as people see them: the list, one version with its plain words
and warnings, checking a body without saving it, and trying a draft on past orders.

Making, changing, approving and retiring a process is done through the `rules` routes
(kind `process`): an AI employee may draft one, only a person approves it. Trying a draft
reads what is kept and writes nothing: no message, no item, no change to an order, and no
call to a system outside Connect Answer.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.engine import SENDER, Engine
from connect.modules.intake.application.ports import Rules, Store
from connect.modules.intake.domain.orders import DOCUMENT_LABEL
from connect.modules.intake.domain.process import (
    PROCESS_KIND,
    PROCESS_OWNER,
    FactValue,
    Process,
    default_process,
    plain_words,
    process_body,
    process_of,
    process_warnings,
)
from connect.modules.intake.domain.process_trace import Trace, TraceInput, trace
from connect.modules.intake.domain.process_try import (
    DEFAULT_TRIES,
    MAX_TRIES,
    PastOrder,
    TryResult,
    stop_reason,
    try_process,
)
from connect.modules.rules.domain.rules import Actor as RuleActor
from connect.modules.rules.domain.rules import RuleSet as SharedRuleSet
from connect.platform.common.errors import (
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)

STOP_REASONS = frozenset({"process_stop", "order_on_hold"})


@dataclass(frozen=True, slots=True)
class Checked:
    """A body checked without saving: cleaned, or the first thing to fix."""

    ok: bool
    error: str = ""
    warnings: tuple[str, ...] = ()
    words: tuple[str, ...] = ()
    body: Mapping[str, Any] | None = None
    process: Process | None = None


@dataclass(frozen=True, slots=True)
class ProcessView:
    rule_set: SharedRuleSet
    checked: Checked


@dataclass(frozen=True, slots=True)
class DryRun:
    """What a process would do on one fax, card by card. Nothing was sent or saved."""

    trace: Trace
    source: str
    """What it was tried on: the order's number, or the sample in words."""
    case_id: UUID | None = None


def check(body: Mapping[str, Any]) -> Checked:
    try:
        process = process_of(body)
    except ValidationError as error:
        return Checked(ok=False, error=str(error))
    return Checked(
        ok=True,
        warnings=tuple(process_warnings(process)),
        words=tuple(plain_words(process)),
        body=process_body(process),
        process=process,
    )


class ProcessDesk:
    def __init__(self, store: Store, engine: Engine, *, rules: Rules | None = None) -> None:
        self._store = store
        self._engine = engine
        self._rules = rules

    async def listed(self, tenant_id: UUID) -> list[ProcessView]:
        return [
            ProcessView(found, check(found.body))
            for found in await self._store.processes(tenant_id)
        ]

    async def one(self, tenant_id: UUID, rule_set_id: UUID) -> ProcessView:
        found = await self._store.process_set(tenant_id, rule_set_id)
        if found is None:
            raise NotFoundError("that process is not in your records")
        return ProcessView(found, check(found.body))

    async def built_in(self, tenant_id: UUID) -> Process:
        """The process orders follow when none of the client's applies: the built-in order,
        with the steps the Intake settings switch off."""
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("the Intake employee is not hired")
        return default_process(agent.settings)

    async def try_draft(
        self, tenant_id: UUID, actor: Actor, rule_set_id: UUID, limit: int = DEFAULT_TRIES
    ) -> TryResult:
        """What the version would do differently on the last `limit` orders. Only those who
        change the rules try one; nothing is written."""
        if not actor.administrator:
            raise PermissionDeniedError("only an owner or an administrator tries a process")
        if not 1 <= limit <= MAX_TRIES:
            raise ValidationError(f"try it on 1 to {MAX_TRIES} orders")
        view = await self.one(tenant_id, rule_set_id)
        process = view.checked.process
        if process is None:
            raise ValidationError(f"this version does not read: {view.checked.error}")
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("the Intake employee is not hired")
        cases = [c for c in await self._store.list_cases(tenant_id, limit=limit) if c.part >= 1]
        orders: list[PastOrder] = []
        for case in cases:
            order = await self._store.get_order(tenant_id, case.order_id) if case.order_id else None
            facts = await self._engine.processes.known_facts(case, agent, order)
            items = await self._store.items(tenant_id, open_only=False, case_id=case.id)
            orders.append(
                PastOrder(
                    case_id=case.id,
                    number=case.number,
                    stage=case.stage,
                    state=case.state,
                    ran=frozenset(step.stage for step in case.steps),
                    marks=case.marks,
                    facts=facts,
                    stops=tuple(
                        stop_reason(item.detail) for item in items if item.reason in STOP_REASONS
                    ),
                )
            )
        return try_process(process, orders)

    async def restore(self, tenant_id: UUID, actor: Actor, rule_set_id: UUID) -> ProcessView:
        """A new draft of the scope with this version's name and body: the next version,
        which applies only once a person publishes it. The version itself never changes."""
        if not actor.administrator:
            raise PermissionDeniedError("only an owner or an administrator changes a process")
        if self._rules is None:
            raise ServiceUnavailableError("processes cannot be changed here")
        found = (await self.one(tenant_id, rule_set_id)).rule_set
        made = await self._rules.draft(
            tenant_id,
            RuleActor.person(actor.user_id),
            PROCESS_OWNER,
            PROCESS_KIND,
            found.scope,
            found.body,
            name=found.name,
            note=f"Restored from version {found.version}",
        )
        return ProcessView(made, check(made.body))

    async def test_run(
        self,
        tenant_id: UUID,
        actor: Actor,
        rule_set_id: UUID,
        *,
        body: Mapping[str, Any] | None = None,
        fax_id: UUID | None = None,
        sample: tuple[bytes, str] | None = None,
    ) -> DryRun:
        """What the process would do on one fax, card by card: a past fax, read as it was,
        or a sample read now by the same readers. `body` is the editor's unsaved body; None
        tries the version as saved. Only reads: nothing is sent, saved or run, and no
        outside system is asked except the readers for a sample."""
        if not actor.administrator:
            raise PermissionDeniedError("only an owner or an administrator tries a process")
        if (fax_id is None) == (sample is None):
            raise ValidationError("choose one past fax or upload one sample")
        view = await self.one(tenant_id, rule_set_id)
        checked = check(body) if body is not None else view.checked
        process = checked.process
        if process is None:
            raise ValidationError(f"this process does not read: {checked.error}")
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("the Intake employee is not hired")
        facts: dict[str, FactValue]
        values: tuple[tuple[str, str], ...]
        pages: list[tuple[str, tuple[int, ...]]]
        case_id: UUID | None = None
        notes: list[str] = []
        if sample is not None:
            data, content_type = sample
            kinds, values = await self._engine.read_sample(
                tenant_id, data=data, content_type=content_type
            )
            labels: dict[str, str] = {str(k): v for k, v in DOCUMENT_LABEL.items()}
            pages = [(labels.get(kind, kind), found) for kind, found in kinds]
            facts = {"case.source": "upload", "case.hours_open": 0}
            source = "the sample you uploaded, read and not kept"
            notes.append(
                "A sample has no patient or order on file yet: facts that need them are not known."
            )
        else:
            assert fax_id is not None
            if await self._store.get_fax(tenant_id, fax_id) is None:
                raise NotFoundError("that fax is not in your records")
            cases = sorted(
                (c for c in await self._store.cases_of_faxes(tenant_id, [fax_id]) if c.part >= 1),
                key=lambda c: c.part,
            )
            if not cases:
                raise ValidationError(
                    "this fax has no order yet: choose another fax or upload it as a sample"
                )
            case = cases[0]
            order = await self._store.get_order(tenant_id, case.order_id) if case.order_id else None
            facts = await self._engine.processes.known_facts(case, agent, order)
            values = tuple((v.name, v.value) for v in case.values)
            pages = [(DOCUMENT_LABEL[d.kind], d.pages) for d in case.documents]
            case_id = case.id
            source = case.number
            if len(cases) > 1:
                notes.append(
                    f"This fax holds {len(cases)} orders; the test run uses the first, "
                    f"{case.number}."
                )
        standings = {
            custom.agent_id: await self._engine.agent_standing(tenant_id, custom.agent_id)
            for custom in process.custom_steps
            if custom.kind == "browser_agent"
        }
        found = trace(
            process,
            agent.settings,
            TraceInput(
                facts=facts,
                values=values,
                pages=pages,
                agents=standings,
                senders={str(k): v for k, v in SENDER.items()},
            ),
        )
        if notes:
            found = Trace(found.cards, (*found.notes, *notes), found.unknown_facts)
        return DryRun(found, source, case_id)
