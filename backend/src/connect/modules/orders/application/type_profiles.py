"""A type's profile (urgency, service or equipment, dates, claim route), the existing
product's order statuses mapped to a status, and order types and AI configs loaded from the
existing product as drafts.

Who may do it is decided before the call: looking needs `orders.see`, changing needs
`orders.types.change`. A loaded order type or AI config is a draft until a person accepts
or dismisses it; accepting never overwrites a type or an AI config that is already there,
and a second load of the same record never changes the draft.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import date, datetime
from typing import Any, Protocol
from uuid import UUID, uuid4

from connect.modules.orders.application.order_types import OrderTypeService, TypeListWriter
from connect.modules.orders.application.ports import ListSource
from connect.modules.orders.domain.order_types import (
    MAX_MINUTES,
    AiConfig,
    ImportState,
    LegacyStatus,
    OrderTypeRecord,
    TypeImport,
    TypeProfile,
    TypeSetup,
    ai_config_kind_of,
    clean_ai_config,
    clean_legacy_status,
    clean_profile,
    delivery_type_of,
    in_effect,
    status_key,
)
from connect.modules.orders.domain.orders import clean_text
from connect.modules.reference.domain.lists import allows
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_PAGE = 200


class TypeProfileStore(Protocol):
    async def profile(self, tenant_id: UUID, code: str) -> TypeProfile | None: ...

    async def profiles(self, tenant_id: UUID) -> dict[str, TypeProfile]:
        """Every saved profile, by type code."""
        ...

    async def save_profile(self, tenant_id: UUID, code: str, profile: TypeProfile) -> None:
        """Changes only the profile of the type; its record and setup stay as they are."""
        ...

    async def legacy_statuses(self, tenant_id: UUID) -> builtins.list[LegacyStatus]: ...

    async def save_legacy_status(self, tenant_id: UUID, entry: LegacyStatus) -> None: ...


class TypeImportStore(Protocol):
    async def add_import(self, item: TypeImport) -> None: ...

    async def save_import(self, item: TypeImport) -> None: ...

    async def get_import(self, tenant_id: UUID, import_id: UUID) -> TypeImport | None: ...

    async def import_by_legacy(
        self, tenant_id: UUID, kind: str, legacy_id: str
    ) -> TypeImport | None: ...

    async def imports(
        self, tenant_id: UUID, *, state: ImportState | None, limit: int, offset: int
    ) -> tuple[builtins.list[TypeImport], int]:
        """Newest first, and how many fit in all."""
        ...


class TypeProfileService:
    def __init__(
        self,
        store: TypeProfileStore,
        types: OrderTypeService,
        *,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._types = types
        self._now = now

    def today(self) -> date:
        return self._now().date()

    async def _code(self, tenant_id: UUID, code: str) -> str:
        return (await self._types.view(tenant_id, code.strip())).code

    async def profile(self, tenant_id: UUID, code: str) -> TypeProfile:
        known = await self._code(tenant_id, code)
        return await self._store.profile(tenant_id, known) or TypeProfile()

    async def profiles(self, tenant_id: UUID) -> dict[str, TypeProfile]:
        return await self._store.profiles(tenant_id)

    async def in_effect(self, tenant_id: UUID, code: str, day: date | None = None) -> bool:
        """Whether the type is in use on the day (today by default)."""
        return in_effect(await self.profile(tenant_id, code), day or self.today())

    async def save_profile(
        self, tenant_id: UUID, by: UUID | None, code: str, profile: TypeProfile
    ) -> TypeProfile:
        known = await self._code(tenant_id, code)
        kept = replace(clean_profile(profile), updated_at=self._now(), updated_by=by)
        await self._store.save_profile(tenant_id, known, kept)
        return kept

    # ---- the existing product's statuses --------------------------------------------------

    async def legacy_statuses(self, tenant_id: UUID) -> list[LegacyStatus]:
        found = await self._store.legacy_statuses(tenant_id)
        return sorted(found, key=lambda e: e.key)

    async def save_legacy_status(
        self, tenant_id: UUID, by: UUID | None, entry: LegacyStatus
    ) -> LegacyStatus:
        """One status mapped, or unmapped with an empty status. Never deleted: the
        original status stays as written."""
        kept = replace(clean_legacy_status(entry), updated_at=self._now(), updated_by=by)
        await self._store.save_legacy_status(tenant_id, kept)
        return kept

    async def note_legacy_status(self, tenant_id: UUID, label: str) -> None:
        """A status seen in a load is listed, unmapped, unless it is already there."""
        if not label.strip():
            return
        known = {e.key for e in await self._store.legacy_statuses(tenant_id)}
        if status_key(label) not in known:
            await self.save_legacy_status(tenant_id, None, LegacyStatus(label))


def _text(row: Mapping[str, Any], name: str, limit: int = 200) -> str:
    return clean_text(row.get(name) or "", limit)


def _day(row: Mapping[str, Any], name: str) -> date | None:
    value = row.get(name)
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise ValidationError(f"{name} is not a date (year-month-day)") from None


def _code(value: object, what: str) -> str:
    code = "".join(str(value or "").split()).upper()
    if not code:
        raise ValidationError(f"{what} needs a code")
    if len(code) > 20:
        raise ValidationError(f"{what}'s code is at most 20 characters")
    return code


def _profile_of(data: Mapping[str, Any]) -> TypeProfile:
    return clean_profile(
        TypeProfile(
            urgency=data.get("urgency") or "",
            service_kind=data.get("service_kind") or "",
            effective_from=_day(data, "effective_from"),
            effective_to=_day(data, "effective_to"),
            claim_route=str(data.get("claim_route") or ""),
        )
    )


class TypeImportService:
    def __init__(
        self,
        store: TypeImportStore,
        types: OrderTypeService,
        type_list: TypeListWriter,
        lists: ListSource,
        profiles: TypeProfileService,
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._types = types
        self._type_list = type_list
        self._lists = lists
        self._profiles = profiles
        self._now = now
        self._new_id = new_id

    # ---- staging (the loader) -------------------------------------------------------------

    async def _fresh(self, tenant_id: UUID, kind: str, legacy_id: str) -> str:
        legacy = legacy_id.strip()
        if not legacy:
            raise ValidationError("a loaded record needs its legacy id")
        if await self._store.import_by_legacy(tenant_id, kind, legacy) is not None:
            raise ConflictError("this record is already a draft: it is never overwritten")
        return legacy

    async def stage_order_type(
        self, tenant_id: UUID, row: Mapping[str, Any], provenance: Mapping[str, Any]
    ) -> TypeImport:
        """A loaded order type kept as a draft. Its values are checked now, so a bad row is
        a problem of the load, not of the person accepting it."""
        legacy = await self._fresh(tenant_id, "order_type", str(row.get("legacy_id") or ""))
        code = _code(row.get("code"), "an order type")
        name = _text(row, "name", 80)
        if not name:
            raise ValidationError("an order type needs a name")
        minutes = row.get("appointment_minutes")
        if minutes is not None and not 5 <= int(minutes) <= MAX_MINUTES:
            raise ValidationError(f"an appointment is 5 to {MAX_MINUTES} minutes")
        data: dict[str, Any] = {
            "description": _text(row, "description", 1000),
            "parent_code": "".join(str(row.get("parent_code") or "").split()).upper()[:20],
            "delivery_type": delivery_type_of(row.get("delivery_type") or ""),
            "urgency": str(row.get("urgency") or ""),
            "service_kind": str(row.get("service_kind") or ""),
            "effective_from": None,
            "effective_to": None,
            "claim_route": str(row.get("claim_route") or ""),
            "tags": [str(t).strip() for t in (row.get("tags") or []) if str(t).strip()][:20],
            "skip_billing_validation": bool(row.get("skip_billing_validation")),
            "skip_insurance_claim": bool(row.get("skip_insurance_claim")),
            "appointment_minutes": int(minutes) if minutes is not None else None,
            "legacy_status": _text(row, "legacy_status", 80),
            "legacy_flags": [
                str(f).strip()[:40] for f in (row.get("legacy_flags") or []) if str(f).strip()
            ][:10],
        }
        profile = _profile_of(
            {**data, **{k: row.get(k) for k in ("effective_from", "effective_to")}}
        )
        data["effective_from"] = (
            profile.effective_from.isoformat() if profile.effective_from else None
        )
        data["effective_to"] = profile.effective_to.isoformat() if profile.effective_to else None
        item = TypeImport(
            id=self._new_id(),
            tenant_id=tenant_id,
            kind="order_type",
            legacy_id=legacy,
            created_at=self._now(),
            code=code,
            name=name,
            data=data,
            source="legacy",
            provenance=dict(provenance),
        )
        await self._store.add_import(item)
        await self._profiles.note_legacy_status(tenant_id, data["legacy_status"])
        return item

    async def stage_ai_config(
        self,
        tenant_id: UUID,
        row: Mapping[str, Any],
        provenance: Mapping[str, Any],
        *,
        order_type_import: UUID | None = None,
    ) -> TypeImport:
        """A loaded AI config kept as a draft, for a type by its code or by the loaded
        order type draft it names."""
        legacy = await self._fresh(tenant_id, "ai_config", str(row.get("legacy_id") or ""))
        code = "".join(str(row.get("order_type_code") or "").split()).upper()
        if order_type_import is not None:
            parent = await self._store.get_import(tenant_id, order_type_import)
            if parent is None or parent.kind != "order_type":
                raise ValidationError("the AI config names an order type that was not loaded")
            code = code or parent.code
        if not code:
            raise ValidationError("an AI config names its order type")
        percent = row.get("minimum_percent")
        checked = clean_ai_config(
            AiConfig(
                id=self._new_id(),
                name=_text(row, "name", 80),
                kind=ai_config_kind_of(row.get("kind") or "qualification"),
                minimum_percent=int(percent) if percent is not None else 0,
                rule_url=str(row.get("rule_url") or ""),
                active=row.get("active") is not False,
            )
        )
        item = TypeImport(
            id=self._new_id(),
            tenant_id=tenant_id,
            kind="ai_config",
            legacy_id=legacy,
            created_at=self._now(),
            code=_code(code, "an AI config's order type"),
            name=checked.name,
            data={
                "order_type_import": str(order_type_import) if order_type_import else None,
                "kind": checked.kind,
                "minimum_percent": checked.minimum_percent,
                "rule_url": checked.rule_url,
                "active": checked.active,
                # Shown to the person, never used to decide: the existing product only
                # stored and showed its minimum qualification.
                "minimum_score_display": _text(row, "minimum_score", 20),
                "default_config": bool(row.get("default_config")),
                "payer_legacy_ids": str(row.get("payer_legacy_ids") or "").split()[:200],
                "rule_version": _text(row, "rule_version", 20),
                "plan_coverage_tags": _text(row, "plan_coverage_tags", 1000),
                "instructions": str(row.get("instructions") or "")[:20000],
            },
            source="legacy",
            provenance=dict(provenance),
        )
        await self._store.add_import(item)
        return item

    # ---- reading --------------------------------------------------------------------------

    async def get(self, tenant_id: UUID, import_id: UUID) -> TypeImport:
        found = await self._store.get_import(tenant_id, import_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that loaded draft is not in your records")
        return found

    async def list(
        self,
        tenant_id: UUID,
        *,
        state: ImportState | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[TypeImport], int]:
        return await self._store.imports(
            tenant_id, state=state, limit=max(1, min(limit, MAX_PAGE)), offset=max(0, offset)
        )

    # ---- deciding -------------------------------------------------------------------------

    async def _draft(self, tenant_id: UUID, import_id: UUID) -> TypeImport:
        found = await self.get(tenant_id, import_id)
        if found.state != "draft":
            raise ConflictError(f"the draft is already {found.state}")
        return found

    async def _decided(
        self, item: TypeImport, by: UUID, state: ImportState, result: str
    ) -> TypeImport:
        decided = replace(
            item, state=state, result=result[:1000], decided_at=self._now(), decided_by=by
        )
        await self._store.save_import(decided)
        return decided

    async def accept(self, tenant_id: UUID, by: UUID, import_id: UUID) -> TypeImport:
        item = await self._draft(tenant_id, import_id)
        if item.kind == "order_type":
            result = await self._accept_type(tenant_id, by, item)
        else:
            result = await self._accept_config(tenant_id, by, item)
        return await self._decided(item, by, "accepted", result)

    async def dismiss(
        self, tenant_id: UUID, by: UUID, import_id: UUID, reason: str = ""
    ) -> TypeImport:
        item = await self._draft(tenant_id, import_id)
        return await self._decided(item, by, "dismissed", clean_text(reason, 500) or "Dismissed")

    async def _codes(self, tenant_id: UUID) -> set[str]:
        return {v.code.upper() for v in await self._types.types(tenant_id)}

    async def _accept_type(self, tenant_id: UUID, by: UUID, item: TypeImport) -> str:
        if item.code.upper() in await self._codes(tenant_id):
            raise ConflictError(
                f"order type {item.code} is already in your list: a loaded draft never"
                " overwrites it; dismiss the draft or change the type yourself"
            )
        data = item.data
        notes: list[str] = []
        await self._type_list.add_option(tenant_id, item.code, item.name)
        parent = str(data.get("parent_code") or "")
        if parent and parent.upper() not in await self._codes(tenant_id):
            notes.append(f"parent {parent} is not an order type, left out")
            parent = ""
        await self._types.save_record(
            tenant_id,
            by,
            OrderTypeRecord(
                tenant_id,
                item.code,
                description=str(data.get("description") or ""),
                parent_code=parent,
                delivery_type=delivery_type_of(data.get("delivery_type") or ""),
            ),
        )
        lists = await self._lists.current(tenant_id)
        tags = tuple(str(t) for t in data.get("tags") or ())
        kept = tuple(t for t in tags if allows(lists, "order_tag", t))
        dropped = [t for t in tags if t not in kept]
        if dropped:
            notes.append(f"tags not in your tag list left out: {', '.join(dropped)}")
        minutes = data.get("appointment_minutes")
        await self._types.save_setup(
            tenant_id,
            by,
            item.code,
            TypeSetup(
                tags=kept,
                legacy_id=item.legacy_id[:40],
                skip_billing_validation=bool(data.get("skip_billing_validation")),
                skip_insurance_claim=bool(data.get("skip_insurance_claim")),
                appointment_minutes=int(minutes) if minutes is not None else None,
            ),
        )
        await self._profiles.save_profile(tenant_id, by, item.code, _profile_of(data))
        return "Added as a new order type" + (f" ({'; '.join(notes)})" if notes else "")

    async def _accept_config(self, tenant_id: UUID, by: UUID, item: TypeImport) -> str:
        data = item.data
        code = item.code
        parent_id = data.get("order_type_import")
        if parent_id:
            parent = await self._store.get_import(tenant_id, UUID(str(parent_id)))
            if parent is None or parent.state != "accepted":
                raise ConflictError("accept the loaded order type first")
            code = parent.code
        if code.upper() not in await self._codes(tenant_id):
            raise ConflictError(f"order type {code} is not in your list: accept or add it first")
        known = next(
            v.code for v in await self._types.types(tenant_id) if v.code.upper() == code.upper()
        )
        setup = await self._types.setup(tenant_id, known)
        if any(c.name.casefold() == item.name.casefold() for c in setup.ai_configs):
            raise ConflictError(
                f"{known} already has an AI config named {item.name}: a loaded draft never"
                " overwrites it"
            )
        config = AiConfig(
            id=self._new_id(),
            name=item.name,
            kind=ai_config_kind_of(data.get("kind") or "qualification"),
            minimum_percent=int(data.get("minimum_percent") or 0),
            rule_url=str(data.get("rule_url") or ""),
            active=data.get("active") is not False,
        )
        await self._types.save_setup(
            tenant_id, by, known, replace(setup, ai_configs=(*setup.ai_configs, config))
        )
        return f"Added to {known}'s AI configs"
