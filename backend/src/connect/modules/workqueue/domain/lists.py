"""The lists of values the work queue owns, kept by the shared `reference` module under the
owner "workqueue". The host adds `DEFAULT_LISTS` to the registry at start-up.

The note type, reason, status and severity lists moved from Intake in wave 1, step 9, with
the keys and starting values Intake had, so a client's saved values carry over (t_0026
moves their owner). Intake's screens show them where they were.
"""

from __future__ import annotations

from connect.modules.reference.domain.lists import ORIGIN_NOTE, ListDef, Origin, options_from

OWNER = "workqueue"


def _list(key: str, label: str, group: str, origin: Origin, text: str = "") -> ListDef:
    return ListDef(
        owner=OWNER,
        key=key,
        label=label,
        group=group,
        options=options_from(text),
        origin=origin,
        note=ORIGIN_NOTE[origin],
    )


DEFAULT_LISTS: tuple[ListDef, ...] = (
    _list(
        "note_type",
        "Note type",
        "Workflow and notes",
        "partial",
        "GEN=General; CPN=Contact patient; SPDEL=Scheduling delivery; ORN0004=Order cancelled; "
        "ORNUND=Order undelivered; ORNPHYAPP=Physician approval; INS=Insurance",
    ),
    _list(
        "note_reason",
        "Note reason",
        "Workflow and notes",
        "partial",
        "Attempt-1=Attempt 1; Attempt-2=Attempt 2; Attempt-3=Attempt 3; IIN=Insurance information; "
        "MISC=Miscellaneous",
    ),
    _list("note_status", "Note status", "Workflow and notes", "existing", "O=Open; C=Closed"),
    _list(
        "note_severity",
        "Note severity",
        "Workflow and notes",
        "partial",
        "N=Normal; H=High; U=Urgent",
    ),
)

KEYS: frozenset[str] = frozenset(item.key for item in DEFAULT_LISTS)
