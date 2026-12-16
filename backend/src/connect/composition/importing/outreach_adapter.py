"""Sam / Outreach target entity adapter (`entity_type="outreach.lead"`) implementing
`TargetEntityPort` without creating direct cross-module imports (ADR / lint-imports)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal, cast
from uuid import UUID

from sqlalchemy import ColumnElement, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.importing.domain.diff import TargetRecord
from connect.modules.importing.domain.matching import compute_identity_keys
from connect.modules.importing.domain.models import (
    FieldDataType,
    FieldDefinition,
    RecordChange,
)
from connect.modules.importing.domain.normalizers import normalize_phone_e164
from connect.modules.importing.domain.target import (
    CustomFieldSpec,
    EntityMatchQuery,
    ResolvedRowOp,
    RevertOutcome,
    RowApplyOutcome,
)
from connect.modules.outreach.domain.orgs import org_key
from connect.modules.outreach.infrastructure.models import (
    SalesDomainBlockRow,
    SalesGroupMemberRow,
    SalesGroupRow,
    SalesLeadRow,
    SalesOrgRow,
    TenantCustomFieldRow,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

_PROTECTED_LEAD_FIELDS: frozenset[str] = frozenset(
    {
        "status",
        "do_not_contact",
        "unsubscribed",
        "bounced",
        "replied",
        "opted_out",
        "consent",
        "dnc",
        "suppressed",
        "stopped",
        "sequence_state",
        "audit",
        "template_id",
        "backup_of",
    }
)

_STANDARD_FIELDS: tuple[FieldDefinition, ...] = (
    FieldDefinition(key="email", label="Email", data_type="email"),
    FieldDefinition(key="first_name", label="First Name", data_type="text"),
    FieldDefinition(key="last_name", label="Last Name", data_type="text"),
    FieldDefinition(key="full_name", label="Full Name", data_type="text"),
    FieldDefinition(key="company", label="Company", data_type="text"),
    FieldDefinition(key="title", label="Job Title", data_type="text"),
    FieldDefinition(key="phone", label="Phone", data_type="phone"),
    FieldDefinition(key="website", label="Website", data_type="url"),
    FieldDefinition(key="city", label="City", data_type="text"),
    FieldDefinition(key="industry", label="Industry", data_type="text"),
    FieldDefinition(key="notes", label="Notes", data_type="text"),
)

_MUTABLE_COLUMNS: frozenset[str] = frozenset(
    {
        "email",
        "first_name",
        "last_name",
        "company",
        "title",
        "phone",
        "website",
        "city",
        "industry",
        "notes",
    }
)

_VALID_TYPES: frozenset[str] = frozenset(
    {"text", "number", "currency", "date", "boolean", "email", "phone", "url", "enum"}
)


def _typed_data_type(value: str) -> FieldDataType:
    if value not in _VALID_TYPES:
        return "text"
    return cast(
        Literal["text", "number", "currency", "date", "boolean", "email", "phone", "url", "enum"],
        value,
    )


def _target_of(row: SalesLeadRow) -> TargetRecord:
    return TargetRecord(
        record_id=str(row.id),
        status=row.status,
        is_stopped=row.status != "active",
        stop_reason=f"Lead is marked {row.status}" if row.status != "active" else "",
        fields={
            "email": row.email,
            "first_name": row.first_name,
            "last_name": row.last_name,
            "company": row.company,
            "title": row.title,
            "phone": row.phone,
            "website": row.website,
            "city": row.city,
            "industry": row.industry,
            "notes": row.notes,
        },
        custom_fields={f"custom.{k}": str(v) for k, v in dict(row.custom_fields or {}).items()},
        protected_fields=_PROTECTED_LEAD_FIELDS,
    )


def _lead_snapshot(row: SalesLeadRow) -> dict[str, Any]:
    return {
        "email": row.email,
        "first_name": row.first_name,
        "last_name": row.last_name,
        "company": row.company,
        "title": row.title,
        "phone": row.phone,
        "website": row.website,
        "city": row.city,
        "industry": row.industry,
        "notes": row.notes,
        "custom_fields": dict(row.custom_fields or {}),
    }


def _compute_composite_hash(payload: dict[str, str]) -> str:
    keys = compute_identity_keys(payload)
    return keys.get("composite_name_company") or keys.get("composite_name_phone") or ""


class LeadTargetAdapter:
    """TargetEntityPort adapter writing directly into Sam's `sales_leads` tables."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @property
    def entity_type(self) -> str:
        return "outreach.lead"

    async def get_standard_fields(self, tenant_id: UUID) -> list[FieldDefinition]:
        del tenant_id
        return list(_STANDARD_FIELDS)

    async def get_custom_fields(self, tenant_id: UUID) -> list[FieldDefinition]:
        rows = await self._session.scalars(
            select(TenantCustomFieldRow)
            .where(
                TenantCustomFieldRow.tenant_id == tenant_id,
                TenantCustomFieldRow.entity_type == self.entity_type,
            )
            .order_by(TenantCustomFieldRow.created_at)
        )
        return [
            FieldDefinition(
                key=f"custom.{row.field_key}",
                label=row.display_label,
                data_type=_typed_data_type(row.data_type),
                is_custom=True,
            )
            for row in rows
        ]

    async def provision_custom_fields(
        self, tenant_id: UUID, specs: Sequence[CustomFieldSpec]
    ) -> list[FieldDefinition]:
        if specs:
            now = utcnow()
            await self._session.execute(
                insert(TenantCustomFieldRow)
                .values(
                    [
                        {
                            "id": new_id(),
                            "tenant_id": tenant_id,
                            "entity_type": self.entity_type,
                            "field_key": spec.field_key,
                            "display_label": spec.display_label[:80] or spec.field_key,
                            "data_type": spec.data_type
                            if spec.data_type in _VALID_TYPES
                            else "text",
                            "validation_rules": {},
                            "is_searchable": True,
                            "exposed_to_ai": True,
                            "created_by_job_id": spec.created_by_job_id,
                            "created_at": now,
                        }
                        for spec in specs
                    ]
                )
                .on_conflict_do_nothing(
                    constraint="tenant_custom_fields_once",
                )
            )
            await self._session.flush()
        return await self.get_custom_fields(tenant_id)

    def get_protected_field_keys(self) -> frozenset[str]:
        return _PROTECTED_LEAD_FIELDS

    async def find_candidate_matches(
        self,
        tenant_id: UUID,
        scope_id: str,
        query: EntityMatchQuery,
    ) -> list[TargetRecord]:
        del scope_id
        clauses: list[ColumnElement[bool]] = []
        if query.emails:
            clauses.append(SalesLeadRow.email.in_(list(query.emails)))
        if query.phones_e164:
            clauses.append(SalesLeadRow.phone_e164.in_(list(query.phones_e164)))
        comp_hashes = [*query.composite_name_companies, *query.composite_name_phones]
        if comp_hashes:
            clauses.append(SalesLeadRow.composite_identity_hash.in_(comp_hashes))

        rows: list[SalesLeadRow] = []
        if clauses:
            found = await self._session.scalars(
                select(SalesLeadRow)
                .where(SalesLeadRow.tenant_id == tenant_id, or_(*clauses))
                .execution_options(populate_existing=True)
            )
            rows.extend(found)

        seen_ids = {r.id for r in rows}
        # Also pull a bounded recent slice of tenant leads when rows < 500 so fuzzy/legacy
        # matching catches slight name/company variations cleanly.
        if len(seen_ids) < 500:
            extra = await self._session.scalars(
                select(SalesLeadRow)
                .where(SalesLeadRow.tenant_id == tenant_id)
                .order_by(SalesLeadRow.updated_at.desc())
                .limit(500)
                .execution_options(populate_existing=True)
            )
            for row in extra:
                if row.id not in seen_ids:
                    rows.append(row)
                    seen_ids.add(row.id)

        return [_target_of(r) for r in rows]

    async def apply_batch(
        self,
        tenant_id: UUID,
        scope_id: str,
        ops: Sequence[ResolvedRowOp],
        *,
        options: dict[str, Any],
    ) -> list[RowApplyOutcome]:
        now = utcnow()
        group_id = await self._resolve_group_id(tenant_id, scope_id, options)
        blocked_domains = set(
            await self._session.scalars(
                select(SalesDomainBlockRow.domain).where(SalesDomainBlockRow.tenant_id == tenant_id)
            )
        )

        outcomes: list[RowApplyOutcome] = []
        for op in ops:
            if op.operation == "insert":
                outcomes.append(
                    await self._apply_insert(
                        tenant_id=tenant_id,
                        op=op,
                        group_id=group_id,
                        blocked_domains=blocked_domains,
                        now=now,
                    )
                )
            else:
                outcomes.append(
                    await self._apply_update(
                        tenant_id=tenant_id,
                        op=op,
                        group_id=group_id,
                        now=now,
                    )
                )
        await self._session.flush()
        return outcomes

    async def revert_changes(
        self,
        tenant_id: UUID,
        changes: Sequence[RecordChange],
        *,
        dry_run: bool = False,
    ) -> list[RevertOutcome]:
        now = utcnow()
        outcomes: list[RevertOutcome] = []
        for change in reversed(changes):
            try:
                lead_id = UUID(change.record_id)
            except ValueError:
                outcomes.append(RevertOutcome(change.id, "skipped_conflict", "invalid record id"))
                continue

            row = await self._session.scalar(
                select(SalesLeadRow)
                .where(SalesLeadRow.tenant_id == tenant_id, SalesLeadRow.id == lead_id)
                .execution_options(populate_existing=True)
            )
            if change.operation == "insert":
                if row is None:
                    outcomes.append(RevertOutcome(change.id, "reverted", "already removed"))
                    continue
                if row.status != "active":
                    outcomes.append(
                        RevertOutcome(
                            change.id,
                            "skipped_conflict",
                            f"lead status changed to {row.status} after import",
                        )
                    )
                    continue
                snap = _lead_snapshot(row)
                if snap != change.after_snapshot:
                    outcomes.append(
                        RevertOutcome(
                            change.id,
                            "skipped_conflict",
                            "record was edited after this import",
                        )
                    )
                    continue
                if not dry_run:
                    await self._session.execute(
                        delete(SalesLeadRow).where(
                            SalesLeadRow.tenant_id == tenant_id, SalesLeadRow.id == lead_id
                        )
                    )
                outcomes.append(RevertOutcome(change.id, "reverted", "deleted imported lead"))
                continue

            # Update / enrich rollback: check per-field post-import modifications.
            if row is None:
                outcomes.append(
                    RevertOutcome(change.id, "skipped_conflict", "record no longer exists")
                )
                continue

            reverted_fields: list[str] = []
            conflicted_fields: list[str] = []
            new_std: dict[str, Any] = {}
            new_custom = dict(row.custom_fields or {})

            for field_name in change.changed_fields:
                expected_after = change.after_snapshot.get(field_name)
                prior_before = change.before_snapshot.get(field_name)
                if field_name.startswith("custom."):
                    key = field_name.removeprefix("custom.")
                    current_val = new_custom.get(key, "")
                    if current_val != ("" if expected_after is None else str(expected_after)):
                        conflicted_fields.append(field_name)
                        continue
                    if not prior_before:
                        new_custom.pop(key, None)
                    else:
                        new_custom[key] = str(prior_before)
                    reverted_fields.append(field_name)
                elif field_name in _MUTABLE_COLUMNS:
                    current_val = getattr(row, field_name, "")
                    if current_val != ("" if expected_after is None else str(expected_after)):
                        conflicted_fields.append(field_name)
                        continue
                    new_std[field_name] = "" if prior_before is None else str(prior_before)
                    reverted_fields.append(field_name)

            if not reverted_fields:
                outcomes.append(
                    RevertOutcome(
                        change.id,
                        "skipped_conflict",
                        f"post-import edits protect {', '.join(conflicted_fields)}",
                    )
                )
                continue

            if not dry_run:
                values: dict[str, Any] = {**new_std, "custom_fields": new_custom, "updated_at": now}
                if "phone" in new_std:
                    p_e164, p_err = normalize_phone_e164(str(new_std["phone"]))
                    values["phone_e164"] = p_e164 if not p_err else ""
                await self._session.execute(
                    update(SalesLeadRow)
                    .where(SalesLeadRow.tenant_id == tenant_id, SalesLeadRow.id == lead_id)
                    .values(**values)
                )

            if conflicted_fields:
                outcomes.append(
                    RevertOutcome(
                        change.id,
                        "partial_conflict",
                        f"kept post-import edits on {', '.join(conflicted_fields)}",
                    )
                )
            else:
                outcomes.append(RevertOutcome(change.id, "reverted", "restored previous fields"))

        if not dry_run:
            await self._session.flush()
        return outcomes

    async def _apply_insert(
        self,
        *,
        tenant_id: UUID,
        op: ResolvedRowOp,
        group_id: UUID | None,
        blocked_domains: set[str],
        now: Any,
    ) -> RowApplyOutcome:
        email = op.payload.get("email", "").strip().lower()[:254]
        phone = op.payload.get("phone", "").strip()[:40]
        first_name = op.payload.get("first_name", "").strip()[:80]
        last_name = op.payload.get("last_name", "").strip()[:80]
        company = op.payload.get("company", "").strip()[:160]

        if not email and not phone and not first_name and not company:
            return RowApplyOutcome(
                import_row_id=op.import_row_id,
                ok=False,
                error="row has no email, phone, or contact/company details",
            )

        if email and "@" in email and email.rpartition("@")[2].lower() in blocked_domains:
            return RowApplyOutcome(
                import_row_id=op.import_row_id,
                ok=False,
                error="organization blocked this email domain",
            )

        org_id, org_dnc = await self._resolve_org(tenant_id, email=email, company=company, now=now)
        if org_dnc:
            return RowApplyOutcome(
                import_row_id=op.import_row_id,
                ok=False,
                error="organization is marked do not contact",
            )

        p_e164, p_err = normalize_phone_e164(phone)
        phone_e164 = p_e164 if not p_err else ""
        comp_hash = _compute_composite_hash(
            {
                "first_name": first_name,
                "last_name": last_name,
                "company": company,
                "phone": phone_e164 or phone,
            }
        )

        lead_id = new_id()
        custom = {str(k): str(v)[:2000] for k, v in op.custom_fields.items() if str(k) and v != ""}
        lead_row = SalesLeadRow(
            id=lead_id,
            tenant_id=tenant_id,
            email=email,
            first_name=first_name,
            last_name=last_name,
            company=company,
            status="active",
            source="file",
            title=op.payload.get("title", "").strip()[:120],
            phone=phone,
            website=op.payload.get("website", "").strip()[:200],
            city=op.payload.get("city", "").strip()[:80],
            industry=op.payload.get("industry", "").strip()[:80],
            notes=op.payload.get("notes", "").strip()[:500],
            guessed="",
            template_id=None,
            certainty="",
            backup_of=None,
            org_id=org_id,
            moved="",
            custom_fields=custom,
            phone_e164=phone_e164,
            composite_identity_hash=comp_hash,
            created_at=now,
            updated_at=now,
        )
        self._session.add(lead_row)
        await self._session.flush()

        if group_id is not None:
            await self._add_to_group(tenant_id, group_id, lead_id, now)

        return RowApplyOutcome(
            import_row_id=op.import_row_id,
            ok=True,
            record_id=str(lead_id),
            operation="insert",
            before_snapshot={},
            after_snapshot=_lead_snapshot(lead_row),
            changed_fields=(),
        )

    async def _apply_update(
        self,
        *,
        tenant_id: UUID,
        op: ResolvedRowOp,
        group_id: UUID | None,
        now: Any,
    ) -> RowApplyOutcome:
        try:
            lead_id = UUID(op.target_record_id)
        except ValueError:
            return RowApplyOutcome(
                import_row_id=op.import_row_id,
                ok=False,
                error="invalid target lead id",
            )

        row = await self._session.scalar(
            select(SalesLeadRow)
            .where(SalesLeadRow.tenant_id == tenant_id, SalesLeadRow.id == lead_id)
            .execution_options(populate_existing=True)
        )
        if row is None:
            return RowApplyOutcome(
                import_row_id=op.import_row_id,
                ok=False,
                error="target lead no longer exists",
            )
        if row.status != "active":
            return RowApplyOutcome(
                import_row_id=op.import_row_id,
                ok=False,
                error=f"protected lead status {row.status} cannot be overwritten",
            )

        before_snap: dict[str, Any] = {}
        after_snap: dict[str, Any] = {}
        changed_fields: list[str] = []
        values: dict[str, Any] = {"updated_at": now}

        limits = {
            "email": 254,
            "first_name": 80,
            "last_name": 80,
            "company": 160,
            "title": 120,
            "phone": 40,
            "website": 200,
            "city": 80,
            "industry": 80,
            "notes": 500,
        }
        for key, new_val in op.payload.items():
            if key in _PROTECTED_LEAD_FIELDS or key not in _MUTABLE_COLUMNS:
                continue
            max_len = limits.get(key, 200)
            cleaned = (
                new_val.strip().lower()[:max_len] if key == "email" else new_val.strip()[:max_len]
            )
            old_val = str(getattr(row, key, ""))
            if old_val == cleaned:
                continue
            before_snap[key] = old_val
            after_snap[key] = cleaned
            values[key] = cleaned
            changed_fields.append(key)

        custom = dict(row.custom_fields or {})
        for raw_key, new_val in op.custom_fields.items():
            ckey = raw_key.removeprefix("custom.")
            old_val = str(custom.get(ckey, ""))
            cleaned = new_val.strip()[:2000]
            if old_val == cleaned:
                continue
            fname = f"custom.{ckey}"
            before_snap[fname] = old_val
            after_snap[fname] = cleaned
            if cleaned == "":
                custom.pop(ckey, None)
            else:
                custom[ckey] = cleaned
            changed_fields.append(fname)

        if any(k.startswith("custom.") for k in changed_fields):
            values["custom_fields"] = custom
        if "phone" in values:
            p_e164, p_err = normalize_phone_e164(str(values["phone"]))
            values["phone_e164"] = p_e164 if not p_err else ""
        if any(k in values for k in ("first_name", "last_name", "company", "phone")):
            values["composite_identity_hash"] = _compute_composite_hash(
                {
                    "first_name": str(values.get("first_name", row.first_name)),
                    "last_name": str(values.get("last_name", row.last_name)),
                    "company": str(values.get("company", row.company)),
                    "phone": str(values.get("phone_e164", values.get("phone", row.phone))),
                }
            )

        if changed_fields:
            await self._session.execute(
                update(SalesLeadRow)
                .where(SalesLeadRow.tenant_id == tenant_id, SalesLeadRow.id == lead_id)
                .values(**values)
            )
        if group_id is not None:
            await self._add_to_group(tenant_id, group_id, lead_id, now)

        return RowApplyOutcome(
            import_row_id=op.import_row_id,
            ok=True,
            record_id=str(lead_id),
            operation=op.operation,
            before_snapshot=before_snap,
            after_snapshot=after_snap,
            changed_fields=tuple(changed_fields),
        )

    async def _resolve_group_id(
        self, tenant_id: UUID, scope_id: str, options: dict[str, Any]
    ) -> UUID | None:
        raw_id = scope_id or str(options.get("group_id", "")).strip()
        if not raw_id:
            new_group_name = str(options.get("new_group", "")).strip()[:80]
            if not new_group_name:
                return None
            existing = await self._session.scalar(
                select(SalesGroupRow).where(
                    SalesGroupRow.tenant_id == tenant_id,
                    func.lower(SalesGroupRow.name) == new_group_name.lower(),
                )
            )
            if existing is not None:
                return existing.id
            created_id = new_id()
            self._session.add(
                SalesGroupRow(
                    id=created_id,
                    tenant_id=tenant_id,
                    name=new_group_name,
                    template_id=None,
                    created_at=utcnow(),
                )
            )
            await self._session.flush()
            return created_id
        try:
            gid = UUID(raw_id)
        except ValueError:
            return None
        exists = await self._session.scalar(
            select(SalesGroupRow.id).where(
                SalesGroupRow.tenant_id == tenant_id, SalesGroupRow.id == gid
            )
        )
        return exists

    async def _add_to_group(self, tenant_id: UUID, group_id: UUID, lead_id: UUID, now: Any) -> None:
        await self._session.execute(
            insert(SalesGroupMemberRow)
            .values(
                group_id=group_id,
                lead_id=lead_id,
                tenant_id=tenant_id,
                added_at=now,
            )
            .on_conflict_do_nothing()
        )

    async def _resolve_org(
        self, tenant_id: UUID, *, email: str, company: str, now: Any
    ) -> tuple[UUID | None, bool]:
        parsed = org_key(email, company)
        if parsed.empty:
            return None, False
        if parsed.domain:
            existing = await self._session.scalar(
                select(SalesOrgRow).where(
                    SalesOrgRow.tenant_id == tenant_id,
                    SalesOrgRow.domain == parsed.domain,
                )
            )
            if existing is not None:
                return existing.id, bool(existing.do_not_contact)
            org_id = new_id()
            await self._session.execute(
                insert(SalesOrgRow)
                .values(
                    id=org_id,
                    tenant_id=tenant_id,
                    name=parsed.name[:160],
                    name_key=parsed.name_key[:160],
                    domain=parsed.domain[:120],
                    do_not_contact=False,
                    created_at=now,
                    updated_at=now,
                )
                .on_conflict_do_nothing(
                    index_elements=["tenant_id", "domain"],
                    index_where=SalesOrgRow.domain != "",
                )
            )
            resolved = await self._session.scalar(
                select(SalesOrgRow).where(
                    SalesOrgRow.tenant_id == tenant_id,
                    SalesOrgRow.domain == parsed.domain,
                )
            )
            if resolved is not None:
                return resolved.id, bool(resolved.do_not_contact)
            return org_id, False

        existing = await self._session.scalar(
            select(SalesOrgRow).where(
                SalesOrgRow.tenant_id == tenant_id,
                SalesOrgRow.domain == "",
                SalesOrgRow.name_key == parsed.name_key,
            )
        )
        if existing is not None:
            return existing.id, bool(existing.do_not_contact)
        org_id = new_id()
        await self._session.execute(
            insert(SalesOrgRow)
            .values(
                id=org_id,
                tenant_id=tenant_id,
                name=parsed.name[:160],
                name_key=parsed.name_key[:160],
                domain="",
                do_not_contact=False,
                created_at=now,
                updated_at=now,
            )
            .on_conflict_do_nothing(
                index_elements=["tenant_id", "name_key"],
                index_where=SalesOrgRow.domain == "",
            )
        )
        resolved = await self._session.scalar(
            select(SalesOrgRow).where(
                SalesOrgRow.tenant_id == tenant_id,
                SalesOrgRow.domain == "",
                SalesOrgRow.name_key == parsed.name_key,
            )
        )
        if resolved is not None:
            return resolved.id, bool(resolved.do_not_contact)
        return org_id, False
