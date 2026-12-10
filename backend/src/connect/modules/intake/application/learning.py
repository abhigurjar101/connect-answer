"""Where Intake keeps what it learns from people, and how a person's settling of a field
becomes a field check.

The engine calls `record` when a person confirms or corrects fields, or approves an order
at review; it reads the client's approved reader hints before reading a fax. With no
`LearningStore` wired, nothing is recorded and no hint is given: Intake works as before.
"""

from __future__ import annotations

import builtins
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol, cast
from uuid import UUID

from connect.modules.intake.application.ports import Files, Store
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.fields import BY_NAME, FieldSpec
from connect.modules.intake.domain.oversight import sender_key
from connect.modules.intake.domain.quality import (
    CheckCount,
    CheckDraft,
    CheckSource,
    FieldCheck,
    LearningItem,
    LearningKind,
    LearningState,
    label_before,
)
from connect.platform.common.ids import new_id


class LearningStore(Protocol):
    """Intake's field checks and learning items, in the tenant's own database."""

    async def add_checks(self, checks: Sequence[FieldCheck]) -> None: ...

    async def checks(
        self, tenant_id: UUID, *, since: datetime, until: datetime, opened: bool = True
    ) -> builtins.list[FieldCheck]:
        """Oldest first, with the sealed parts opened. With `opened` false the sealed parts
        (before, after, label) are left empty and not read: for counting only."""
        ...

    async def check_counts(
        self, tenant_id: UUID, *, since: datetime, until: datetime
    ) -> builtins.list[CheckCount]:
        """The checks made from `since` up to `until`, added up by field, document kind,
        method, level and source. No check is read one by one."""
        ...

    async def add_item(self, item: LearningItem) -> None: ...

    async def save_item(self, item: LearningItem) -> None: ...

    async def get_item(self, tenant_id: UUID, item_id: UUID) -> LearningItem | None: ...

    async def item_by_key(
        self, tenant_id: UUID, kind: LearningKind, key: str
    ) -> LearningItem | None:
        """The newest item of this kind with this key."""
        ...

    async def items(
        self,
        tenant_id: UUID,
        kind: LearningKind,
        *,
        state: LearningState | None = None,
        limit: int = 500,
    ) -> builtins.list[LearningItem]:
        """Newest first."""
        ...


def page_lines(data: bytes) -> dict[int, tuple[str, ...]]:
    """The text of each page from the words kept beside a fax (see `engine.words_json`)."""
    pages: dict[int, tuple[str, ...]] = {}
    for page in cast(list[dict[str, Any]], json.loads(data)):
        pages[int(page["n"])] = tuple(str(line[0]) for line in cast(list[Any], page["l"]))
    return pages


async def record(
    learning: LearningStore,
    store: Store,
    files: Files,
    case: Case,
    drafts: Sequence[CheckDraft],
    *,
    source: CheckSource,
    by: UUID | None,
    now: datetime,
) -> list[FieldCheck]:
    """Keep field checks for what a person settled on a case. For a correction, the words
    in front of the person's value on the page are looked up, for reader hints."""
    if not drafts:
        return []
    lines: tuple[str, ...] = ()
    if any(not draft.right and draft.written for draft in drafts):
        fax = await store.get_fax(case.tenant_id, case.fax_id)
        if fax is not None:
            try:
                pages = page_lines(await files.get(key=f"{fax.file_key}.words.json"))
            except Exception:
                pages = {}
            lines = tuple(line for number in sorted(pages) for line in pages[number])
    checks: list[FieldCheck] = []
    for draft in drafts:
        spec = BY_NAME.get(draft.field)
        label = ""
        if not draft.right and lines and spec is not None:
            label = label_before(lines, spec.kind, draft.written, draft.value)
        checks.append(
            FieldCheck(
                id=new_id(),
                tenant_id=case.tenant_id,
                case_id=case.id,
                at=now,
                field=draft.field,
                document=draft.document,
                method=draft.method,
                level=draft.level,
                right=draft.right,
                source=source,
                by=by,
                fax_id=case.fax_id,
                before=draft.before,
                after=draft.after,
                label=label,
            )
        )
    await learning.add_checks(checks)
    return checks


@dataclass(frozen=True, slots=True)
class ReaderHint:
    """A label a person approved: faxes from this sender put this field after this label."""

    field: str
    sender: str
    label: str


def hint_of(item: LearningItem) -> ReaderHint | None:
    field = str(item.data.get("field", ""))
    sender = str(item.data.get("sender", ""))
    label = str(item.sealed.get("label", ""))
    if not field or not sender or not label:
        return None
    return ReaderHint(field, sender, label)


async def approved_hints(learning: LearningStore, tenant_id: UUID) -> list[ReaderHint]:
    found: list[ReaderHint] = []
    for item in await learning.items(tenant_id, "reader_hint", state="approved"):
        hint = hint_of(item)
        if hint is not None:
            found.append(hint)
    return found


def hinted(
    specs: Sequence[FieldSpec], hints: Sequence[ReaderHint], sender: str
) -> tuple[FieldSpec, ...]:
    """The fields to read, with the client's approved hints for this sender added to the
    field's description, which the readers get as context. A hint only says where to look:
    a value is still kept only when its words are on the page."""
    key = sender_key(sender)
    extra: dict[str, list[str]] = {}
    for hint in hints:
        if key and hint.sender == key:
            extra.setdefault(hint.field, []).append(hint.label)
    if not extra:
        return tuple(specs)
    out: list[FieldSpec] = []
    for spec in specs:
        labels = extra.get(spec.name)
        if labels:
            words = " or ".join(f"'{label}'" for label in dict.fromkeys(labels))
            spec = FieldSpec(
                spec.name,
                spec.label,
                spec.kind,
                f"{spec.description} On faxes from this sender it is usually written after "
                f"{words}.",
                spec.critical,
                spec.many,
            )
        out.append(spec)
    return tuple(out)


Clock = Callable[[], datetime]
