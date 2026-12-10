"""The organization's own knowledge in its database (`t_0093`): sources and their history,
passages, rule proposals, golden cases and the library updates it read."""

from __future__ import annotations

import builtins
import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.knowledge.domain.passages import Passage, SearchFilter
from connect.modules.knowledge.domain.policy_rules import (
    CaseResult,
    GoldenCase,
    PolicyOrigin,
    RegressionRun,
    requirement_body,
    requirement_of,
)
from connect.modules.knowledge.domain.sources import (
    Governance,
    HistoryLine,
    OrgSource,
    Proposal,
    Viewer,
)
from connect.modules.knowledge.infrastructure.library_repository import (
    passage_filter,
    passage_of,
    vector_text,
)

_BATCH = 1000
_SOURCE_COLUMNS = (
    "id, tenant_id, title, kind, review_status, version, owner_user_id, owner_name, scope,"
    " effective_from, effective_to, next_review_on, document_id, text, reviewed_by,"
    " reviewed_at, note, created_at, created_by, updated_at, updated_by, governance"
)
_PROPOSAL_COLUMNS = (
    "id, tenant_id, origin_kind, origin_ref, origin_title, origin_version, name, scope,"
    " requirements, dropped, state, reader, regression, rule_set_id, created_at, created_by,"
    " updated_at, submitted_at, submitted_by, note"
)
_CASE_COLUMNS = (
    "id, tenant_id, name, facts, expected, hcpcs, payer, active, note, created_at, created_by"
)
_PASSAGE_COLUMNS = (
    "p.key, p.source_id, p.ordinal, p.title, p.text, p.citation, p.hcpcs, p.payer,"
    " p.jurisdiction, p.effective_from, p.effective_to, p.embedding, p.plan"
)


def governance_of(raw: object) -> Governance:
    data = cast(dict[str, Any], raw) if isinstance(raw, dict) else {}
    state = str(data.get("access_state") or "accessible")
    return Governance(
        original_location=str(data.get("original_location") or ""),
        licence=str(data.get("licence") or ""),
        dataset_schema=str(data.get("dataset_schema") or ""),
        refresh_cadence=str(data.get("refresh_cadence") or ""),
        visible_to=tuple(str(v) for v in data.get("visible_to") or ()),
        access_state="inaccessible" if state == "inaccessible" else "accessible",
        access_note=str(data.get("access_note") or ""),
    )


def governance_json(governance: Governance) -> str:
    return json.dumps(
        {
            "original_location": governance.original_location,
            "licence": governance.licence,
            "dataset_schema": governance.dataset_schema,
            "refresh_cadence": governance.refresh_cadence,
            "visible_to": list(governance.visible_to),
            "access_state": governance.access_state,
            "access_note": governance.access_note,
        }
    )


def _source(row: Any) -> OrgSource:
    scope = cast(dict[str, list[str]], row.scope or {})
    return OrgSource(
        id=row.id,
        tenant_id=row.tenant_id,
        title=row.title,
        kind=row.kind,
        review_status=row.review_status,
        version=int(row.version),
        owner_user_id=row.owner_user_id,
        owner_name=row.owner_name,
        scope={k: tuple(v) for k, v in scope.items()},
        effective_from=row.effective_from,
        effective_to=row.effective_to,
        next_review_on=row.next_review_on,
        document_id=row.document_id,
        text=row.text,
        reviewed_by=row.reviewed_by,
        reviewed_at=row.reviewed_at,
        note=row.note,
        created_at=row.created_at,
        created_by=row.created_by,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
        governance=governance_of(row.governance),
    )


def _source_params(source: OrgSource) -> dict[str, Any]:
    return {
        "id": source.id,
        "tenant_id": source.tenant_id,
        "title": source.title,
        "kind": source.kind,
        "review_status": source.review_status,
        "version": source.version,
        "owner_user_id": source.owner_user_id,
        "owner_name": source.owner_name,
        "scope": json.dumps({k: list(v) for k, v in source.scope.items()}),
        "effective_from": source.effective_from,
        "effective_to": source.effective_to,
        "next_review_on": source.next_review_on,
        "document_id": source.document_id,
        "text": source.text,
        "reviewed_by": source.reviewed_by,
        "reviewed_at": source.reviewed_at,
        "note": source.note,
        "created_at": source.created_at,
        "created_by": source.created_by,
        "updated_at": source.updated_at,
        "updated_by": source.updated_by,
        "governance": governance_json(source.governance),
    }


def regression_json(run: RegressionRun | None) -> str | None:
    if run is None:
        return None
    return json.dumps(
        {
            "ran_at": run.ran_at.isoformat(),
            "results": [
                {
                    "case_id": str(r.case_id),
                    "name": r.name,
                    "expected": r.expected,
                    "got": r.got,
                    "outcomes": [[k, o] for k, o in r.outcomes],
                }
                for r in run.results
            ],
        }
    )


def regression_of(raw: object) -> RegressionRun | None:
    if not isinstance(raw, dict):
        return None
    data = cast(dict[str, Any], raw)
    return RegressionRun(
        ran_at=datetime.fromisoformat(str(data["ran_at"])),
        results=tuple(
            CaseResult(
                case_id=UUID(str(r["case_id"])),
                name=str(r["name"]),
                expected=r["expected"],
                got=r["got"],
                outcomes=tuple((str(k), o) for k, o in r.get("outcomes", [])),
            )
            for r in data.get("results", [])
        ),
    )


def _proposal(row: Any) -> Proposal:
    return Proposal(
        id=row.id,
        tenant_id=row.tenant_id,
        origin=PolicyOrigin(
            kind=row.origin_kind,
            ref=row.origin_ref,
            title=row.origin_title,
            version=row.origin_version,
        ),
        name=row.name,
        scope=cast(dict[str, str], row.scope or {}),
        requirements=tuple(
            requirement_of(r, i)
            for i, r in enumerate(cast(list[dict[str, Any]], row.requirements or []))
        ),
        dropped=tuple(cast(list[str], row.dropped or [])),
        state=row.state,
        reader=row.reader,
        regression=regression_of(row.regression),
        rule_set_id=row.rule_set_id,
        created_at=row.created_at,
        created_by=row.created_by,
        updated_at=row.updated_at,
        submitted_at=row.submitted_at,
        submitted_by=row.submitted_by,
        note=row.note,
    )


def _proposal_params(proposal: Proposal) -> dict[str, Any]:
    return {
        "id": proposal.id,
        "tenant_id": proposal.tenant_id,
        "origin_kind": proposal.origin.kind,
        "origin_ref": proposal.origin.ref,
        "origin_title": proposal.origin.title,
        "origin_version": proposal.origin.version,
        "name": proposal.name,
        "scope": json.dumps(dict(proposal.scope)),
        "requirements": json.dumps([requirement_body(r) for r in proposal.requirements]),
        "dropped": json.dumps(list(proposal.dropped)),
        "state": proposal.state,
        "reader": proposal.reader,
        "regression": regression_json(proposal.regression),
        "rule_set_id": proposal.rule_set_id,
        "created_at": proposal.created_at,
        "created_by": proposal.created_by,
        "updated_at": proposal.updated_at,
        "submitted_at": proposal.submitted_at,
        "submitted_by": proposal.submitted_by,
        "note": proposal.note,
    }


def _case(row: Any) -> GoldenCase:
    return GoldenCase(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        facts=cast(dict[str, object], row.facts or {}),
        expected=row.expected,
        hcpcs=row.hcpcs,
        payer=row.payer,
        active=bool(row.active),
        note=row.note,
        created_at=row.created_at,
        created_by=row.created_by,
    )


def _case_params(case: GoldenCase) -> dict[str, Any]:
    return {
        "id": case.id,
        "tenant_id": case.tenant_id,
        "name": case.name,
        "facts": json.dumps(dict(case.facts)),
        "expected": case.expected,
        "hcpcs": case.hcpcs,
        "payer": case.payer,
        "active": case.active,
        "note": case.note,
        "created_at": case.created_at,
        "created_by": case.created_by,
    }


def _org_passage(row: Any) -> Passage:
    return passage_of(row, "organization")


class SqlOrgStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _run(
        self, sql: str, params: Mapping[str, Any] | Sequence[Mapping[str, Any]] | None = None
    ) -> Any:
        if isinstance(params, Sequence):
            return await self._session.execute(text(sql), list(params))
        return await self._session.execute(text(sql), dict(params or {}))

    # ---- sources -----------------------------------------------------------------------

    async def sources(
        self,
        tenant_id: UUID,
        *,
        status: str,
        kind: str,
        query: str,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[OrgSource], int]:
        clauses = ["tenant_id = :tenant"]
        params: dict[str, Any] = {"tenant": tenant_id}
        if status:
            clauses.append("review_status = :status")
            params["status"] = status
        if kind:
            clauses.append("kind = :kind")
            params["kind"] = kind
        if query:
            clauses.append("(title ILIKE :q OR owner_name ILIKE :q)")
            params["q"] = f"%{query.replace('%', '').replace('_', ' ')}%"
        where = " AND ".join(clauses)
        rows = await self._run(
            f"SELECT {_SOURCE_COLUMNS} FROM public.knowledge_org_sources WHERE {where}"
            " ORDER BY updated_at DESC, id LIMIT :limit OFFSET :offset",
            {**params, "limit": limit, "offset": offset},
        )
        total = (
            await self._run(
                f"SELECT count(*) FROM public.knowledge_org_sources WHERE {where}", params
            )
        ).scalar_one()
        return [_source(r) for r in rows], int(total)

    async def source(self, tenant_id: UUID, source_id: UUID) -> OrgSource | None:
        row = (
            await self._run(
                f"SELECT {_SOURCE_COLUMNS} FROM public.knowledge_org_sources"
                " WHERE tenant_id = :tenant AND id = :id",
                {"tenant": tenant_id, "id": source_id},
            )
        ).first()
        return _source(row) if row is not None else None

    async def add_source(self, source: OrgSource) -> None:
        await self._run(
            f"INSERT INTO public.knowledge_org_sources ({_SOURCE_COLUMNS}) VALUES (:id,"
            " :tenant_id, :title, :kind, :review_status, :version, :owner_user_id, :owner_name,"
            " CAST(:scope AS jsonb), :effective_from, :effective_to, :next_review_on,"
            " :document_id, :text, :reviewed_by, :reviewed_at, :note, :created_at, :created_by,"
            " :updated_at, :updated_by, CAST(:governance AS jsonb))",
            _source_params(source),
        )

    async def save_source(self, source: OrgSource) -> None:
        await self._run(
            "UPDATE public.knowledge_org_sources SET title = :title, kind = :kind,"
            " review_status = :review_status, version = :version, owner_user_id ="
            " :owner_user_id, owner_name = :owner_name, scope = CAST(:scope AS jsonb),"
            " effective_from = :effective_from, effective_to = :effective_to, next_review_on ="
            " :next_review_on, document_id = :document_id, text = :text, reviewed_by ="
            " :reviewed_by, reviewed_at = :reviewed_at, note = :note, updated_at = :updated_at,"
            " updated_by = :updated_by, governance = CAST(:governance AS jsonb)"
            " WHERE tenant_id = :tenant_id AND id = :id",
            _source_params(source),
        )

    async def add_history(self, line: HistoryLine) -> None:
        await self._run(
            "INSERT INTO public.knowledge_org_source_history (id, tenant_id, source_id, at,"
            " by_user, action, version, note) VALUES (:id, :tenant, :source, :at, :by,"
            " :action, :version, :note)",
            {
                "id": line.id,
                "tenant": line.tenant_id,
                "source": line.source_id,
                "at": line.at,
                "by": line.by,
                "action": line.action,
                "version": line.version,
                "note": line.note,
            },
        )

    async def history(self, tenant_id: UUID, source_id: UUID) -> builtins.list[HistoryLine]:
        rows = await self._run(
            "SELECT id, tenant_id, source_id, at, by_user, action, version, note FROM"
            " public.knowledge_org_source_history WHERE tenant_id = :tenant AND source_id ="
            " :source ORDER BY at, id",
            {"tenant": tenant_id, "source": source_id},
        )
        return [
            HistoryLine(
                r.id, r.tenant_id, r.source_id, r.at, r.by_user, r.action, int(r.version), r.note
            )
            for r in rows
        ]

    # ---- passages ----------------------------------------------------------------------

    async def replace_passages(
        self, tenant_id: UUID, source_id: UUID, passages: Sequence[Passage]
    ) -> None:
        await self._run(
            "DELETE FROM public.knowledge_org_passages"
            " WHERE tenant_id = :tenant AND source_id = :source",
            {"tenant": tenant_id, "source": source_id},
        )
        values = [
            {
                "key": p.key,
                "tenant": tenant_id,
                "source": source_id,
                "ordinal": p.ordinal,
                "title": p.title[:300],
                "text": p.text,
                "citation": p.citation,
                "hcpcs": list(p.hcpcs),
                "payer": p.payer,
                "jurisdiction": p.jurisdiction,
                "effective_from": p.effective_from,
                "effective_to": p.effective_to,
                "embedding": vector_text(p.embedding),
                "plan": p.plan[:100],
            }
            for p in passages
        ]
        for start in range(0, len(values), _BATCH):
            await self._run(
                "INSERT INTO public.knowledge_org_passages (key, tenant_id, source_id, ordinal,"
                " title, text, citation, hcpcs, payer, jurisdiction, effective_from,"
                " effective_to, embedding, plan) VALUES (:key, :tenant, :source, :ordinal,"
                " :title, :text, :citation, :hcpcs, :payer, :jurisdiction, :effective_from,"
                " :effective_to, CAST(:embedding AS real[]), :plan)",
                values[start : start + _BATCH],
            )

    async def passages(
        self,
        tenant_id: UUID,
        where: SearchFilter,
        *,
        query_words: Sequence[str],
        limit: int,
        viewer: Viewer | None = None,
    ) -> builtins.list[Passage]:
        clause, params = passage_filter(where, query_words, plans=True)
        keys = (
            [f"user:{viewer.user_id}", *(f"role:{r.lower()}" for r in viewer.roles)]
            if viewer is not None
            else ["-"]
        )
        params.update(
            tenant=tenant_id,
            limit=limit,
            viewer_id=viewer.user_id if viewer is not None else None,
            viewer_keys=keys,
        )
        rows = await self._run(
            f"SELECT {_PASSAGE_COLUMNS} FROM public.knowledge_org_passages p"
            " JOIN public.knowledge_org_sources s ON s.id = p.source_id"
            " AND s.review_status = 'approved'"
            " AND coalesce(s.governance->>'access_state', 'accessible') = 'accessible'"
            " AND (jsonb_array_length("
            "coalesce(s.governance->'visible_to', CAST('[]' AS jsonb))) = 0"
            " OR s.owner_user_id = CAST(:viewer_id AS uuid)"
            " OR s.governance->'visible_to' ?| CAST(:viewer_keys AS text[]))"
            f" WHERE p.tenant_id = :tenant AND {clause}"
            " ORDER BY (p.text ILIKE ANY(:patterns)) DESC, p.key LIMIT :limit",
            params,
        )
        return [_org_passage(r) for r in rows]

    async def save_embeddings(
        self, tenant_id: UUID, vectors: Mapping[str, Sequence[float]]
    ) -> None:
        values = [
            {"key": k, "tenant": tenant_id, "embedding": vector_text(v)} for k, v in vectors.items()
        ]
        for start in range(0, len(values), _BATCH):
            await self._run(
                "UPDATE public.knowledge_org_passages SET embedding = CAST(:embedding AS real[])"
                " WHERE tenant_id = :tenant AND key = :key",
                values[start : start + _BATCH],
            )

    # ---- proposals ---------------------------------------------------------------------

    async def proposals(
        self, tenant_id: UUID, *, state: str, limit: int, offset: int
    ) -> tuple[builtins.list[Proposal], int]:
        where = "tenant_id = :tenant" + (" AND state = :state" if state else "")
        params: dict[str, Any] = {"tenant": tenant_id}
        if state:
            params["state"] = state
        rows = await self._run(
            f"SELECT {_PROPOSAL_COLUMNS} FROM public.knowledge_rule_proposals WHERE {where}"
            " ORDER BY updated_at DESC, id LIMIT :limit OFFSET :offset",
            {**params, "limit": limit, "offset": offset},
        )
        total = (
            await self._run(
                f"SELECT count(*) FROM public.knowledge_rule_proposals WHERE {where}", params
            )
        ).scalar_one()
        return [_proposal(r) for r in rows], int(total)

    async def proposal(self, tenant_id: UUID, proposal_id: UUID) -> Proposal | None:
        row = (
            await self._run(
                f"SELECT {_PROPOSAL_COLUMNS} FROM public.knowledge_rule_proposals"
                " WHERE tenant_id = :tenant AND id = :id",
                {"tenant": tenant_id, "id": proposal_id},
            )
        ).first()
        return _proposal(row) if row is not None else None

    async def add_proposal(self, proposal: Proposal) -> None:
        await self._run(
            f"INSERT INTO public.knowledge_rule_proposals ({_PROPOSAL_COLUMNS}) VALUES (:id,"
            " :tenant_id, :origin_kind, :origin_ref, :origin_title, :origin_version, :name,"
            " CAST(:scope AS jsonb), CAST(:requirements AS jsonb), CAST(:dropped AS jsonb),"
            " :state, :reader, CAST(:regression AS jsonb), :rule_set_id, :created_at,"
            " :created_by, :updated_at, :submitted_at, :submitted_by, :note)",
            _proposal_params(proposal),
        )

    async def save_proposal(self, proposal: Proposal) -> None:
        await self._run(
            "UPDATE public.knowledge_rule_proposals SET name = :name, scope = CAST(:scope AS"
            " jsonb), requirements = CAST(:requirements AS jsonb), state = :state, regression ="
            " CAST(:regression AS jsonb), rule_set_id = :rule_set_id, updated_at = :updated_at,"
            " submitted_at = :submitted_at, submitted_by = :submitted_by, note = :note"
            " WHERE tenant_id = :tenant_id AND id = :id",
            _proposal_params(proposal),
        )

    # ---- golden cases ------------------------------------------------------------------

    async def cases(self, tenant_id: UUID) -> builtins.list[GoldenCase]:
        rows = await self._run(
            f"SELECT {_CASE_COLUMNS} FROM public.knowledge_golden_cases WHERE tenant_id = :tenant"
            " ORDER BY name, id",
            {"tenant": tenant_id},
        )
        return [_case(r) for r in rows]

    async def case(self, tenant_id: UUID, case_id: UUID) -> GoldenCase | None:
        row = (
            await self._run(
                f"SELECT {_CASE_COLUMNS} FROM public.knowledge_golden_cases"
                " WHERE tenant_id = :tenant AND id = :id",
                {"tenant": tenant_id, "id": case_id},
            )
        ).first()
        return _case(row) if row is not None else None

    async def add_case(self, case: GoldenCase) -> None:
        await self._run(
            f"INSERT INTO public.knowledge_golden_cases ({_CASE_COLUMNS}) VALUES (:id, :tenant_id,"
            " :name, CAST(:facts AS jsonb), :expected, :hcpcs, :payer, :active, :note,"
            " :created_at, :created_by)",
            _case_params(case),
        )

    async def save_case(self, case: GoldenCase) -> None:
        await self._run(
            "UPDATE public.knowledge_golden_cases SET name = :name, facts = CAST(:facts AS jsonb),"
            " expected = :expected, hcpcs = :hcpcs, payer = :payer, active = :active, note ="
            " :note WHERE tenant_id = :tenant_id AND id = :id",
            _case_params(case),
        )

    # ---- library updates read ----------------------------------------------------------

    async def reads(self, tenant_id: UUID) -> set[UUID]:
        rows = await self._run(
            "SELECT change_id FROM public.knowledge_update_reads WHERE tenant_id = :tenant",
            {"tenant": tenant_id},
        )
        return {cast(UUID, r.change_id) for r in rows}

    async def mark_read(self, tenant_id: UUID, change_id: UUID, by: UUID) -> None:
        await self._run(
            "INSERT INTO public.knowledge_update_reads (tenant_id, change_id, read_at, read_by)"
            " VALUES (:tenant, :change, now(), :by) ON CONFLICT DO NOTHING",
            {"tenant": tenant_id, "change": change_id, "by": by},
        )
