"""The shared library in the platform database (`pl_0009`). Public reference data only.

The caller owns the session and commits (a staff request commits it with the staff audit
log; a job commits its own)."""

from __future__ import annotations

import builtins
import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.knowledge.domain.library import (
    Change,
    Diff,
    Impact,
    Item,
    OrgImpact,
    Release,
    RuleHit,
    Source,
    SourceInfo,
    Touch,
)
from connect.modules.knowledge.domain.passages import Passage, SearchFilter

_BATCH = 1000

_SOURCE_COLUMNS = (
    "code, name, publisher, kind, access, url, licence_note, cadence, active, auto_check,"
    " updated_at, updated_by"
)
_RELEASE_COLUMNS = (
    "id, source_code, version, effective_from, effective_to, retrieved_at, file_name, sha256,"
    " snapshot_key, licence_note, item_count, state, recorded_by, previous_id, approved_by,"
    " approved_at, published_by, published_at, decided_note, note"
)
_ITEM_COLUMNS = (
    "item_key, title, body, text, hcpcs, payer, jurisdiction, effective_from, effective_to"
)
_CHANGE_COLUMNS = (
    "id, source_code, release_id, previous_release_id, kind, added, removed, changed,"
    " added_count, removed_count, changed_count, impact, state, created_at, created_by,"
    " decided_by, decided_at, note"
)
_PASSAGE_COLUMNS = (
    "p.key, p.release_id, p.item_key, p.ordinal, p.title, p.text, p.citation, p.hcpcs,"
    " p.payer, p.jurisdiction, p.effective_from, p.effective_to, p.embedding"
)


def _source(row: Any) -> Source:
    return Source(
        code=row.code,
        name=row.name,
        publisher=row.publisher,
        kind=row.kind,
        access=row.access,
        url=row.url,
        licence_note=row.licence_note,
        cadence=row.cadence,
        active=bool(row.active),
        auto_check=bool(row.auto_check),
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


def _release(row: Any) -> Release:
    return Release(
        id=cast(UUID, row.id),
        source_code=row.source_code,
        version=row.version,
        effective_from=row.effective_from,
        effective_to=row.effective_to,
        retrieved_at=row.retrieved_at,
        file_name=row.file_name,
        sha256=row.sha256,
        snapshot_key=row.snapshot_key,
        licence_note=row.licence_note,
        item_count=int(row.item_count),
        state=row.state,
        recorded_by=row.recorded_by,
        previous_id=row.previous_id,
        approved_by=row.approved_by,
        approved_at=row.approved_at,
        published_by=row.published_by,
        published_at=row.published_at,
        decided_note=row.decided_note,
        note=row.note,
    )


def _release_params(release: Release) -> dict[str, Any]:
    return {
        "id": release.id,
        "source_code": release.source_code,
        "version": release.version,
        "effective_from": release.effective_from,
        "effective_to": release.effective_to,
        "retrieved_at": release.retrieved_at,
        "file_name": release.file_name,
        "sha256": release.sha256,
        "snapshot_key": release.snapshot_key,
        "licence_note": release.licence_note,
        "item_count": release.item_count,
        "state": release.state,
        "recorded_by": release.recorded_by,
        "previous_id": release.previous_id,
        "approved_by": release.approved_by,
        "approved_at": release.approved_at,
        "published_by": release.published_by,
        "published_at": release.published_at,
        "decided_note": release.decided_note,
        "note": release.note,
    }


def _item(row: Any) -> Item:
    return Item(
        key=row.item_key,
        title=row.title,
        body=cast(dict[str, Any], row.body or {}),
        text=row.text,
        hcpcs=tuple(row.hcpcs or ()),
        payer=row.payer,
        jurisdiction=row.jurisdiction,
        effective_from=row.effective_from,
        effective_to=row.effective_to,
    )


def impact_json(impact: Impact | None) -> str | None:
    if impact is None:
        return None
    return json.dumps(
        {
            "assessed_at": impact.assessed_at.isoformat(),
            "codes": list(impact.codes),
            "policies": list(impact.policies),
            "organizations": [
                {
                    "tenant_id": str(o.tenant_id),
                    "rules": [
                        {"id": str(r.rule_set_id), "name": r.name, "kind": r.kind, "why": r.why}
                        for r in o.rules
                    ],
                    "open_orders": o.open_orders,
                    "order_ids": [str(i) for i in o.order_ids],
                    "order_types": [_touch_json(t) for t in o.order_types],
                    "checks": [_touch_json(t) for t in o.checks],
                    "workflows": [_touch_json(t) for t in o.workflows],
                    "error": o.error,
                }
                for o in impact.organizations
            ],
        }
    )


def _touch_json(touch: Touch) -> dict[str, str]:
    return {"ref": touch.ref, "name": touch.name, "why": touch.why}


def _touches(raw: object) -> tuple[Touch, ...]:
    if not isinstance(raw, list):
        return ()
    rows = cast(list[dict[str, Any]], raw)
    return tuple(
        Touch(str(t.get("ref", "")), str(t.get("name", "")), str(t.get("why", ""))) for t in rows
    )


def impact_of(raw: object) -> Impact | None:
    if not isinstance(raw, dict):
        return None
    data = cast(dict[str, Any], raw)
    return Impact(
        assessed_at=datetime.fromisoformat(str(data.get("assessed_at"))),
        codes=tuple(str(c) for c in data.get("codes", [])),
        policies=tuple(str(p) for p in data.get("policies", [])),
        organizations=tuple(
            OrgImpact(
                tenant_id=UUID(str(o["tenant_id"])),
                rules=tuple(
                    RuleHit(UUID(str(r["id"])), str(r["name"]), str(r["kind"]), str(r["why"]))
                    for r in o.get("rules", [])
                ),
                open_orders=int(o.get("open_orders", 0)),
                order_ids=tuple(UUID(str(i)) for i in o.get("order_ids", [])),
                order_types=_touches(o.get("order_types")),
                checks=_touches(o.get("checks")),
                workflows=_touches(o.get("workflows")),
                error=str(o.get("error", "")),
            )
            for o in data.get("organizations", [])
        ),
    )


def _change(row: Any) -> Change:
    return Change(
        id=cast(UUID, row.id),
        source_code=row.source_code,
        release_id=row.release_id,
        previous_release_id=row.previous_release_id,
        kind=row.kind,
        diff=Diff(
            added=tuple(cast(list[str], row.added or [])),
            removed=tuple(cast(list[str], row.removed or [])),
            changed=tuple(cast(list[str], row.changed or [])),
            added_count=int(row.added_count),
            removed_count=int(row.removed_count),
            changed_count=int(row.changed_count),
        ),
        impact=impact_of(row.impact),
        state=row.state,
        created_at=row.created_at,
        created_by=row.created_by,
        decided_by=row.decided_by,
        decided_at=row.decided_at,
        note=row.note,
    )


def _change_params(change: Change) -> dict[str, Any]:
    return {
        "id": change.id,
        "source_code": change.source_code,
        "release_id": change.release_id,
        "previous_release_id": change.previous_release_id,
        "kind": change.kind,
        "added": json.dumps(list(change.diff.added)),
        "removed": json.dumps(list(change.diff.removed)),
        "changed": json.dumps(list(change.diff.changed)),
        "added_count": change.diff.added_count,
        "removed_count": change.diff.removed_count,
        "changed_count": change.diff.changed_count,
        "impact": impact_json(change.impact),
        "state": change.state,
        "created_at": change.created_at,
        "created_by": change.created_by,
        "decided_by": change.decided_by,
        "decided_at": change.decided_at,
        "note": change.note,
    }


def passage_of(row: Any, scope: str = "public") -> Passage:
    origin = row.release_id if scope == "public" else row.source_id
    return Passage(
        key=row.key,
        scope=scope,  # type: ignore[arg-type]
        origin_id=cast(UUID, origin),
        item_key=row.item_key if scope == "public" else str(row.source_id),
        ordinal=int(row.ordinal),
        title=row.title,
        text=row.text,
        citation=row.citation,
        hcpcs=tuple(row.hcpcs or ()),
        payer=row.payer,
        jurisdiction=row.jurisdiction,
        effective_from=row.effective_from,
        effective_to=row.effective_to,
        embedding=tuple(float(v) for v in (row.embedding or ())),
        plan=str(getattr(row, "plan", "") or ""),
    )


def passage_filter(
    where: SearchFilter, query_words: Sequence[str], prefix: str = "p.", *, plans: bool = False
) -> tuple[str, dict[str, Any]]:
    """The SQL conditions for the search filters, and a rank that puts passages holding a
    query word first."""
    clauses: list[str] = []
    params: dict[str, Any] = {}
    if where.payer:
        clauses.append(f"{prefix}payer = :payer")
        params["payer"] = where.payer
    if where.hcpcs:
        clauses.append(f":hcpcs = ANY({prefix}hcpcs)")
        params["hcpcs"] = where.hcpcs
    if where.jurisdiction:
        clauses.append(f"{prefix}jurisdiction ILIKE :jurisdiction")
        params["jurisdiction"] = f"%{_like(where.jurisdiction)}%"
    if where.state_terms:
        # National policies (no jurisdiction) apply in every state.
        clauses.append(
            f"({prefix}jurisdiction = '' OR {prefix}jurisdiction ILIKE ANY(:state_terms))"
        )
        params["state_terms"] = [f"%{_like(t)}%" for t in where.state_terms]
    if where.plan and plans:
        # The shared library's passages hold no plan: they apply to every plan.
        clauses.append(f"({prefix}plan = '' OR {prefix}plan = :plan)")
        params["plan"] = where.plan
    if where.date_of_service is not None:
        clauses.append(
            f"({prefix}effective_from IS NULL OR {prefix}effective_from <= :dos)"
            f" AND ({prefix}effective_to IS NULL OR {prefix}effective_to >= :dos)"
        )
        params["dos"] = where.date_of_service
    patterns = [f"%{_like(w)}%" for w in list(query_words)[:10]]
    params["patterns"] = patterns or ["%"]
    return " AND ".join(clauses) or "TRUE", params


def _like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def vector_text(values: Sequence[float]) -> list[float]:
    return [float(v) for v in values]


class SqlLibraryStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _run(
        self, sql: str, params: Mapping[str, Any] | Sequence[Mapping[str, Any]] | None = None
    ) -> Any:
        if isinstance(params, Sequence):
            return await self._session.execute(text(sql), list(params))
        return await self._session.execute(text(sql), dict(params or {}))

    # ---- sources -----------------------------------------------------------------------

    async def sources(self) -> builtins.list[Source]:
        rows = await self._run(
            f"SELECT {_SOURCE_COLUMNS} FROM public.knowledge_sources ORDER BY code"
        )
        return [_source(r) for r in rows]

    async def source(self, code: str) -> Source | None:
        row = (
            await self._run(
                f"SELECT {_SOURCE_COLUMNS} FROM public.knowledge_sources WHERE code = :code",
                {"code": code},
            )
        ).first()
        return _source(row) if row is not None else None

    async def save_source(self, source: Source) -> None:
        await self._run(
            "UPDATE public.knowledge_sources SET url = :url, active = :active,"
            " auto_check = :auto_check, updated_at = :at, updated_by = :by WHERE code = :code",
            {
                "url": source.url,
                "active": source.active,
                "auto_check": source.auto_check,
                "at": source.updated_at,
                "by": source.updated_by,
                "code": source.code,
            },
        )

    async def ensure_source(self, info: SourceInfo) -> None:
        """A catalogue entry added after `pl_0009` gets its row, switched on, never checked
        automatically. Its kind is kept as `code_set` where the table does not yet know the
        kind (the fee schedule): the catalogue in code says what it is."""
        known = (
            "code_set",
            "coverage_policy",
            "required_list",
            "exclusion_list",
            "competitive_bidding",
            "device",
            "recall",
            "product_classification",
        )
        await self._run(
            "INSERT INTO public.knowledge_sources (code, name, publisher, kind, access, url,"
            " licence_note, cadence, active, auto_check, updated_at, updated_by) VALUES (:code,"
            " :name, :publisher, :kind, :access, :url, :licence, :cadence, true, false, now(),"
            " 'catalogue') ON CONFLICT (code) DO NOTHING",
            {
                "code": info.code,
                "name": info.name,
                "publisher": info.publisher,
                "kind": info.kind if info.kind in known else "code_set",
                "access": info.access,
                "url": info.url,
                "licence": info.licence_note,
                "cadence": info.cadence,
            },
        )

    # ---- releases ----------------------------------------------------------------------

    async def releases(
        self, source_code: str, *, limit: int, offset: int
    ) -> tuple[builtins.list[Release], int]:
        rows = await self._run(
            f"SELECT {_RELEASE_COLUMNS} FROM public.knowledge_releases WHERE source_code = :code"
            " ORDER BY retrieved_at DESC, id LIMIT :limit OFFSET :offset",
            {"code": source_code, "limit": limit, "offset": offset},
        )
        total = (
            await self._run(
                "SELECT count(*) FROM public.knowledge_releases WHERE source_code = :code",
                {"code": source_code},
            )
        ).scalar_one()
        return [_release(r) for r in rows], int(total)

    async def release(self, release_id: UUID, *, lock: bool = False) -> Release | None:
        row = (
            await self._run(
                f"SELECT {_RELEASE_COLUMNS} FROM public.knowledge_releases WHERE id = :id"
                + (" FOR UPDATE" if lock else ""),
                {"id": release_id},
            )
        ).first()
        return _release(row) if row is not None else None

    async def published(self, source_code: str, *, lock: bool = False) -> Release | None:
        row = (
            await self._run(
                f"SELECT {_RELEASE_COLUMNS} FROM public.knowledge_releases"
                " WHERE source_code = :code AND state = 'published'"
                + (" FOR UPDATE" if lock else ""),
                {"code": source_code},
            )
        ).first()
        return _release(row) if row is not None else None

    async def latest_superseded(self, source_code: str, *, before: UUID) -> Release | None:
        current = await self.release(before)
        if current is None or current.previous_id is None:
            return None
        found = await self.release(current.previous_id)
        return found if found is not None and found.state == "superseded" else None

    async def same_file(self, source_code: str, sha256: str) -> Release | None:
        row = (
            await self._run(
                f"SELECT {_RELEASE_COLUMNS} FROM public.knowledge_releases"
                " WHERE source_code = :code AND sha256 = :sha AND state <> 'rejected'"
                " ORDER BY retrieved_at DESC LIMIT 1",
                {"code": source_code, "sha": sha256},
            )
        ).first()
        return _release(row) if row is not None else None

    async def pending_counts(self) -> dict[str, int]:
        rows = await self._run(
            "SELECT source_code, count(*) AS n FROM public.knowledge_releases"
            " WHERE state IN ('pending', 'approved') GROUP BY source_code"
        )
        return {r.source_code: int(r.n) for r in rows}

    async def add_release(self, release: Release, items: Sequence[Item]) -> None:
        await self._run(
            f"INSERT INTO public.knowledge_releases ({_RELEASE_COLUMNS}) VALUES (:id,"
            " :source_code, :version, :effective_from, :effective_to, :retrieved_at, :file_name,"
            " :sha256, :snapshot_key, :licence_note, :item_count, :state, :recorded_by,"
            " :previous_id, :approved_by, :approved_at, :published_by, :published_at,"
            " :decided_note, :note)",
            _release_params(release),
        )
        values = [
            {
                "release_id": release.id,
                "key": i.key,
                "title": i.title,
                "body": json.dumps(dict(i.body), default=str, ensure_ascii=False),
                "text": i.text,
                "hcpcs": list(i.hcpcs),
                "payer": i.payer,
                "jurisdiction": i.jurisdiction,
                "effective_from": i.effective_from,
                "effective_to": i.effective_to,
                "fingerprint": i.fingerprint(),
            }
            for i in items
        ]
        for start in range(0, len(values), _BATCH):
            await self._run(
                "INSERT INTO public.knowledge_items (release_id, item_key, title, body, text,"
                " hcpcs, payer, jurisdiction, effective_from, effective_to, fingerprint) VALUES"
                " (:release_id, :key, :title, CAST(:body AS jsonb), :text, :hcpcs, :payer,"
                " :jurisdiction, :effective_from, :effective_to, :fingerprint)",
                values[start : start + _BATCH],
            )

    async def save_release(self, release: Release) -> None:
        await self._run(
            "UPDATE public.knowledge_releases SET state = :state, effective_from ="
            " :effective_from, effective_to = :effective_to, previous_id = :previous_id,"
            " approved_by = :approved_by, approved_at = :approved_at, published_by ="
            " :published_by, published_at = :published_at, decided_note = :decided_note,"
            " note = :note WHERE id = :id",
            _release_params(release),
        )

    # ---- items -------------------------------------------------------------------------

    async def fingerprints(self, release_id: UUID) -> dict[str, str]:
        rows = await self._run(
            "SELECT item_key, fingerprint FROM public.knowledge_items WHERE release_id = :id",
            {"id": release_id},
        )
        return {r.item_key: r.fingerprint for r in rows}

    async def items(
        self, release_id: UUID, *, query: str, limit: int, offset: int
    ) -> tuple[builtins.list[Item], int]:
        where = "release_id = :id"
        params: dict[str, Any] = {"id": release_id, "limit": limit, "offset": offset}
        if query:
            where += " AND (item_key ILIKE :q OR title ILIKE :q OR :code = ANY(hcpcs))"
            params["q"] = f"%{_like(query)}%"
            params["code"] = query.upper()
        rows = await self._run(
            f"SELECT {_ITEM_COLUMNS} FROM public.knowledge_items WHERE {where}"
            " ORDER BY item_key LIMIT :limit OFFSET :offset",
            params,
        )
        count_params = {k: v for k, v in params.items() if k not in ("limit", "offset")}
        total = (
            await self._run(
                f"SELECT count(*) FROM public.knowledge_items WHERE {where}", count_params
            )
        ).scalar_one()
        return [_item(r) for r in rows], int(total)

    async def items_by_key(self, release_id: UUID, keys: Sequence[str]) -> builtins.list[Item]:
        if not keys:
            return []
        rows = await self._run(
            f"SELECT {_ITEM_COLUMNS} FROM public.knowledge_items"
            " WHERE release_id = :id AND item_key = ANY(:keys)",
            {"id": release_id, "keys": list(keys)},
        )
        return [_item(r) for r in rows]

    async def item(self, release_id: UUID, key: str) -> Item | None:
        found = await self.items_by_key(release_id, [key])
        return found[0] if found else None

    async def items_with_body_words(
        self, release_id: UUID, field: str, words: Sequence[str], *, limit: int = 200
    ) -> builtins.list[Item]:
        """Rows whose body field contains any of the words (case set aside): the recall
        check finds a maker's recalls by the recalling firm (wave 2)."""
        patterns = [f"%{_like(w)}%" for w in words if w.strip()]
        if not patterns:
            return []
        rows = await self._run(
            f"SELECT {_ITEM_COLUMNS} FROM public.knowledge_items"
            " WHERE release_id = :id AND body ->> :field ILIKE ANY(:patterns)"
            " ORDER BY item_key LIMIT :limit",
            {"id": release_id, "field": field, "patterns": patterns, "limit": max(1, limit)},
        )
        return [_item(r) for r in rows]

    # ---- changes -----------------------------------------------------------------------

    async def items_relating(self, release_id: UUID, lcd: str) -> builtins.list[Item]:
        rows = await self._run(
            f"SELECT {_ITEM_COLUMNS} FROM public.knowledge_items WHERE release_id = :release"
            " AND body->'related_lcds' @> CAST(:wanted AS jsonb) ORDER BY item_key LIMIT 200",
            {"release": release_id, "wanted": json.dumps([lcd])},
        )
        return [_item(r) for r in rows]

    async def add_change(self, change: Change) -> None:
        await self._run(
            f"INSERT INTO public.knowledge_changes ({_CHANGE_COLUMNS}) VALUES (:id, :source_code,"
            " :release_id, :previous_release_id, :kind, CAST(:added AS jsonb), CAST(:removed AS"
            " jsonb), CAST(:changed AS jsonb), :added_count, :removed_count, :changed_count,"
            " CAST(:impact AS jsonb), :state, :created_at, :created_by, :decided_by,"
            " :decided_at, :note)",
            _change_params(change),
        )

    async def save_change(self, change: Change) -> None:
        await self._run(
            "UPDATE public.knowledge_changes SET impact = CAST(:impact AS jsonb), state = :state,"
            " previous_release_id = :previous_release_id, decided_by = :decided_by,"
            " decided_at = :decided_at, note = :note WHERE id = :id",
            _change_params(change),
        )

    async def change_of(self, release_id: UUID) -> Change | None:
        row = (
            await self._run(
                f"SELECT {_CHANGE_COLUMNS} FROM public.knowledge_changes WHERE release_id = :id"
                " ORDER BY created_at DESC LIMIT 1",
                {"id": release_id},
            )
        ).first()
        return _change(row) if row is not None else None

    async def changes(
        self, *, published_only: bool, limit: int, offset: int
    ) -> tuple[builtins.list[Change], int]:
        where = "state IN ('published', 'recorded')" if published_only else "TRUE"
        rows = await self._run(
            f"SELECT {_CHANGE_COLUMNS} FROM public.knowledge_changes WHERE {where}"
            " ORDER BY coalesce(decided_at, created_at) DESC, id LIMIT :limit OFFSET :offset",
            {"limit": limit, "offset": offset},
        )
        total = (
            await self._run(f"SELECT count(*) FROM public.knowledge_changes WHERE {where}")
        ).scalar_one()
        return [_change(r) for r in rows], int(total)

    # ---- passages ----------------------------------------------------------------------

    async def replace_passages(self, release_id: UUID, passages: Sequence[Passage]) -> None:
        await self.remove_passages(release_id)
        values = [
            {
                "key": p.key,
                "release_id": release_id,
                "item_key": p.item_key,
                "ordinal": p.ordinal,
                "title": p.title,
                "text": p.text,
                "citation": p.citation,
                "hcpcs": list(p.hcpcs),
                "payer": p.payer,
                "jurisdiction": p.jurisdiction,
                "effective_from": p.effective_from,
                "effective_to": p.effective_to,
                "embedding": vector_text(p.embedding),
            }
            for p in passages
        ]
        for start in range(0, len(values), _BATCH):
            await self._run(
                "INSERT INTO public.knowledge_passages (key, release_id, item_key, ordinal, title,"
                " text, citation, hcpcs, payer, jurisdiction, effective_from, effective_to,"
                " embedding) VALUES (:key, :release_id, :item_key, :ordinal, :title, :text,"
                " :citation, :hcpcs, :payer, :jurisdiction, :effective_from, :effective_to,"
                " CAST(:embedding AS real[]))",
                values[start : start + _BATCH],
            )

    async def remove_passages(self, release_id: UUID) -> None:
        await self._run(
            "DELETE FROM public.knowledge_passages WHERE release_id = :id", {"id": release_id}
        )

    async def passages(
        self, where: SearchFilter, *, query_words: Sequence[str], limit: int
    ) -> builtins.list[Passage]:
        clause, params = passage_filter(where, query_words)
        params["limit"] = limit
        rows = await self._run(
            f"SELECT {_PASSAGE_COLUMNS} FROM public.knowledge_passages p"
            " JOIN public.knowledge_releases r ON r.id = p.release_id AND r.state = 'published'"
            f" WHERE {clause}"
            " ORDER BY (p.text ILIKE ANY(:patterns)) DESC, p.effective_from DESC NULLS LAST,"
            " p.key LIMIT :limit",
            params,
        )
        return [passage_of(r) for r in rows]

    async def save_embeddings(self, vectors: Mapping[str, Sequence[float]]) -> None:
        values = [{"key": k, "embedding": vector_text(v)} for k, v in vectors.items()]
        for start in range(0, len(values), _BATCH):
            await self._run(
                "UPDATE public.knowledge_passages SET embedding = CAST(:embedding AS real[])"
                " WHERE key = :key",
                values[start : start + _BATCH],
            )
