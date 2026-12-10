"""GF15: where the AI's part of an order stops, what Hand over gives the client's order
system, and the person's task after it.

An organization sets an endpoint (`Endpoint` in `domain/workflow.py`) and switches it on
after its preview; until then every order runs to Done exactly as before. An approved
process may name its own endpoint for the orders that follow it (`domain/process.py`).

- `stop_after`: the step after which the AI's part ends. Later steps never run
  (`Settings.after_endpoint`); the order counts as complete for the AI's part.
- `scope`: at Hand over, the whole order (as before), the patient only, or the patient and
  the order's documents, through the client's order system's optional operations (GF16).
- `task`: the person's task once the AI stops ("Create the sales order"), for a role, as a
  "Needs you" item on the order (`endpoint_task`). The case shows "Stopped at: <step>;
  waiting on: <task>" until a person marks it done.

`EndpointRun` is what happened on one case, kept in its sealed record. It holds an id the
order system gave, never a patient's details.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from connect.modules.intake.domain.workflow import (
    ENDPOINT_STAGES,
    HANDOVER_SCOPES,
    SCOPE_LABEL,
    STAGE_LABEL,
    STAGES,
    CaseState,
    Endpoint,
    EndpointTask,
    HandoverScope,
    Settings,
    Stage,
)
from connect.platform.common.errors import ValidationError

MAX_LABEL = 120
MAX_INSTRUCTIONS = 1000
MAX_DUE_HOURS = 720
PREVIEW_DEFAULT = 20
PREVIEW_MAX = 50
SCOPE_WORDS = "hand over the whole order, the patient, or the patient and documents"
_ROLE = re.compile(r"^[a-z][a-z0-9_-]{0,59}$")
"""A role's key: owner, admin, member, or one of the organization's own roles."""


# ---- reading and checking ---------------------------------------------------------------


def clean_task(task: EndpointTask | None) -> EndpointTask | None:
    if task is None:
        return None
    label = " ".join(task.label.split())
    if not label:
        raise ValidationError("name the person's task after the AI stops")
    if len(label) > MAX_LABEL:
        raise ValidationError(f"keep the task's name under {MAX_LABEL} characters")
    role = task.role.strip().lower()
    if role and not _ROLE.match(role):
        raise ValidationError("choose the role that owns the task from your roles")
    instructions = task.instructions.strip()
    if len(instructions) > MAX_INSTRUCTIONS:
        raise ValidationError(f"keep the instructions under {MAX_INSTRUCTIONS} characters")
    if task.due_hours is not None and not 1 <= task.due_hours <= MAX_DUE_HOURS:
        raise ValidationError(f"the task's due time is 1 to {MAX_DUE_HOURS} hours")
    return EndpointTask(label, role, instructions, task.due_hours)


def clean_endpoint(endpoint: Endpoint) -> Endpoint:
    """Refuse an endpoint the engine could not keep to."""
    if endpoint.stop_after not in ENDPOINT_STAGES:
        raise ValidationError(f"the AI cannot stop after {STAGE_LABEL[endpoint.stop_after]}")
    if endpoint.scope not in HANDOVER_SCOPES:
        raise ValidationError(SCOPE_WORDS)
    if endpoint.scope != "order" and endpoint.stop_after != "handover":
        raise ValidationError(
            "only Hand over gives the patient or the documents to your order system: "
            "stop after Hand over to use that scope"
        )
    return Endpoint(endpoint.stop_after, endpoint.scope, clean_task(endpoint.task))


def _int_or_none(value: object, what: str) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool) or not isinstance(value, int | str):
        raise ValidationError(f"{what} is a whole number")
    try:
        return int(value)
    except ValueError:
        raise ValidationError(f"{what} is a whole number") from None


def endpoint_of(raw: object) -> Endpoint:
    """An endpoint from a body (a process's or the settings route's)."""
    if not isinstance(raw, Mapping):
        raise ValidationError("the endpoint is an object")
    item: Mapping[str, Any] = raw  # pyright: ignore[reportUnknownVariableType]
    stop_after = str(item.get("stop_after") or "handover")
    if stop_after not in STAGES:
        raise ValidationError(f"unknown step: {stop_after[:40]}")
    scope = str(item.get("scope") or "order")
    if scope not in HANDOVER_SCOPES:
        raise ValidationError(SCOPE_WORDS)
    task_raw = item.get("task")
    task: EndpointTask | None = None
    if task_raw not in (None, {}):
        if not isinstance(task_raw, Mapping):
            raise ValidationError("the person's task is an object")
        t: Mapping[str, Any] = task_raw  # pyright: ignore[reportUnknownVariableType]
        task = EndpointTask(
            label=str(t.get("label") or ""),
            role=str(t.get("role") or ""),
            instructions=str(t.get("instructions") or ""),
            due_hours=_int_or_none(t.get("due_hours"), "the task's due time"),
        )
    return clean_endpoint(
        Endpoint(
            stop_after=stop_after,  # pyright: ignore[reportArgumentType]
            scope=scope,  # pyright: ignore[reportArgumentType]
            task=task,
        )
    )


def endpoint_json(endpoint: Endpoint) -> dict[str, Any]:
    task = endpoint.task
    return {
        "stop_after": endpoint.stop_after,
        "scope": endpoint.scope,
        "task": None
        if task is None
        else {
            "label": task.label,
            "role": task.role,
            "instructions": task.instructions,
            "due_hours": task.due_hours,
        },
    }


ENDPOINT_SCHEMA: dict[str, Any] = {
    "type": ["object", "null"],
    "properties": {
        "stop_after": {"type": "string", "enum": list(ENDPOINT_STAGES)},
        "scope": {"type": "string", "enum": list(HANDOVER_SCOPES)},
        "task": {
            "type": ["object", "null"],
            "properties": {
                "label": {"type": "string", "maxLength": MAX_LABEL},
                "role": {"type": "string"},
                "instructions": {"type": "string", "maxLength": MAX_INSTRUCTIONS},
                "due_hours": {"type": ["integer", "null"], "minimum": 1, "maximum": MAX_DUE_HOURS},
            },
        },
    },
}


# ---- words ------------------------------------------------------------------------------


def task_words(task: EndpointTask) -> str:
    return f"{task.label} ({task.role} role)" if task.role else task.label


def endpoint_words(endpoint: Endpoint) -> str:
    """The endpoint in one sentence, as the settings card and the process say it."""
    said = f"The AI stops after {STAGE_LABEL[endpoint.stop_after]}"
    if endpoint.stop_after == "handover":
        said += f", handing over {SCOPE_LABEL[endpoint.scope].lower()}"
    said += "."
    if endpoint.task is not None:
        said += f" Then a person: {task_words(endpoint.task)}."
    return said


def endpoint_warnings(endpoint: Endpoint, settings: Settings) -> list[str]:
    """What a person should know before switching it on. Never refused."""
    said: list[str] = []
    order = settings.order
    if endpoint.stop_after in order and order.index(endpoint.stop_after) < order.index("review"):
        said.append(
            f"Orders stop before Review: no person reviews them in Intake. "
            f"{'The person task is the check.' if endpoint.task else 'Add a person task.'}"
        )
    if not settings.switched_on(endpoint.stop_after) and endpoint.stop_after != "order":
        said.append(
            f"{STAGE_LABEL[endpoint.stop_after]} is switched off, so orders stop after the "
            "last step before it that runs."
        )
    if endpoint.scope != "order":
        said.append(
            "Hand over does not enter the order in your order system: it finds or adds the "
            "patient there"
            + (
                " and puts the order's documents on the patient."
                if endpoint.scope != "patient"
                else "."
            )
            + " Each step runs only when it is switched on in Integrations > Order system; "
            "otherwise a person is asked."
        )
    if endpoint.task is None:
        said.append("No person task: the order shows only where the AI stopped.")
    return said


# ---- what happened on a case --------------------------------------------------------------

TaskState = Literal["none", "open", "done"]


@dataclass(frozen=True, slots=True)
class EndpointRun:
    """Where a case's AI part stopped, and the person's task after it."""

    stopped_at: Stage
    """The configured step the AI stops after."""
    last: Stage
    """The last step that ran before Done (the stop step, or an earlier one that ran when
    it is switched off)."""
    scope: HandoverScope
    at: datetime
    task_label: str = ""
    task_role: str = ""
    task_item: UUID | None = None
    task_done_at: datetime | None = None
    task_done_by: UUID | None = None
    patient_ref: str = ""
    """The patient's id in the client's order system, when Hand over found or added one."""
    patient_created: bool = False
    files: int = 0
    """Documents put on the patient there."""

    @property
    def task_state(self) -> TaskState:
        if not self.task_label:
            return "none"
        return "done" if self.task_done_at is not None else "open"

    @property
    def words(self) -> str:
        """ "Stopped at: Hand over; waiting on: Create the sales order (intake role)"."""
        said = f"Stopped at: {STAGE_LABEL[self.stopped_at]}"
        task = task_words(EndpointTask(self.task_label, self.task_role))
        if self.task_state == "open":
            said += f"; waiting on: {task}"
        elif self.task_state == "done":
            said += f"; done by a person: {task}"
        return said


def _when(value: object) -> datetime | None:
    return datetime.fromisoformat(value) if isinstance(value, str) and value else None


def _id(value: object) -> UUID | None:
    return UUID(value) if isinstance(value, str) and value else None


def run_json(run: EndpointRun) -> dict[str, Any]:
    return {
        "stopped_at": run.stopped_at,
        "last": run.last,
        "scope": run.scope,
        "at": run.at.isoformat(),
        "task_label": run.task_label,
        "task_role": run.task_role,
        "task_item": str(run.task_item) if run.task_item else None,
        "task_done_at": run.task_done_at.isoformat() if run.task_done_at else None,
        "task_done_by": str(run.task_done_by) if run.task_done_by else None,
        "patient_ref": run.patient_ref,
        "patient_created": run.patient_created,
        "files": run.files,
    }


def run_from(raw: object) -> EndpointRun | None:
    if not isinstance(raw, Mapping):
        return None
    item: Mapping[str, Any] = raw  # pyright: ignore[reportUnknownVariableType]
    stopped = str(item.get("stopped_at") or "")
    last = str(item.get("last") or stopped)
    scope = str(item.get("scope") or "order")
    at = _when(item.get("at"))
    if stopped not in STAGES or last not in STAGES or scope not in HANDOVER_SCOPES or at is None:
        return None
    return EndpointRun(
        stopped_at=stopped,  # pyright: ignore[reportArgumentType]
        last=last,  # pyright: ignore[reportArgumentType]
        scope=scope,  # pyright: ignore[reportArgumentType]
        at=at,
        task_label=str(item.get("task_label") or ""),
        task_role=str(item.get("task_role") or ""),
        task_item=_id(item.get("task_item")),
        task_done_at=_when(item.get("task_done_at")),
        task_done_by=_id(item.get("task_done_by")),
        patient_ref=str(item.get("patient_ref") or ""),
        patient_created=item.get("patient_created") is True,
        files=int(item.get("files") or 0),
    )


# ---- the preview --------------------------------------------------------------------------

PreviewAct = Literal["will_stop", "past", "finished"]
"""`will_stop`: the order has not reached the endpoint; it will stop there. `past`: it is
already after the endpoint; it finishes at its next move without the later steps.
`finished`: done or closed; nothing changes for it."""


@dataclass(frozen=True, slots=True)
class PreviewCase:
    case_id: UUID
    case_number: str
    stage: Stage
    act: PreviewAct
    skipped: tuple[Stage, ...]
    """Steps it would have run that it no longer runs."""


@dataclass(frozen=True, slots=True)
class Preview:
    endpoint: Endpoint
    words: str
    warnings: tuple[str, ...]
    cases: tuple[PreviewCase, ...]
    processes: int = 0
    """Approved processes that name an endpoint of their own: their orders follow it."""


def clean_last(last: int) -> int:
    if not 1 <= last <= PREVIEW_MAX:
        raise ValidationError(f"look at 1 to {PREVIEW_MAX} orders")
    return last


def preview_case(
    case_id: UUID,
    number: str,
    stage: Stage,
    state: CaseState,
    before: Settings,
    endpoint: Endpoint,
) -> PreviewCase:
    """What switching `endpoint` on would change for one order, from `before` (the
    settings without it). Reads only."""
    after = replace(before, endpoint=endpoint, endpoint_on=True)
    order = before.order if stage in before.order else STAGES
    later: list[Stage] = [s for s in order[order.index(stage) :] if s != "done"]
    skipped: tuple[Stage, ...] = tuple(s for s in later if before.runs(s) and not after.runs(s))
    if state in ("done", "closed"):
        return PreviewCase(case_id, number, stage, "finished", ())
    if after.after_endpoint(stage):
        return PreviewCase(case_id, number, stage, "past", skipped)
    return PreviewCase(case_id, number, stage, "will_stop", skipped)


def preview_of(
    endpoint: Endpoint,
    settings: Settings,
    cases: Sequence[tuple[UUID, str, Stage, CaseState]],
    *,
    processes: int = 0,
) -> Preview:
    before = replace(settings, endpoint_on=False)
    return Preview(
        endpoint=endpoint,
        words=endpoint_words(endpoint),
        warnings=tuple(endpoint_warnings(endpoint, before)),
        cases=tuple(
            preview_case(case_id, number, stage, state, before, endpoint)
            for case_id, number, stage, state in cases
        ),
        processes=processes,
    )
