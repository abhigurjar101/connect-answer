"""An order type's own setup, beside its code and name in the `order_type` list.

The list keeps the code, the name and whether the type is in use; everything else a client
sets for a type is kept by orders here (t_0079): a description and a position, a parent
type (a sub-type), the delivery type, the default lines a new order gets (for every branch,
or one branch: a branch package), the diagnosis codes its orders may carry and how strictly
(any, warn, limit), template PDFs to print from its orders, the shipping package defaults,
the message sent for each event, the codes outside systems use for it, the device setting
fields its orders keep, and automatic status moves. Whether its orders need an approval is
kept in the type settings (t_0069) and shown with the record.

Cloning a type copies its setup to a new code. Nothing here is medical: the diagnosis codes
of a type are a list of allowed codes, not anybody's diagnosis; an order's device setting
values are sealed where they are stored.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any, Literal, get_args
from uuid import UUID

from connect.modules.orders.domain.orders import (
    MOVES,
    STATUS_LABEL,
    STATUSES,
    OrderStatus,
    clean_code,
    clean_text,
)
from connect.platform.common.errors import ValidationError

DeliveryType = Literal["", "courier", "shipment", "pickup", "other"]
DELIVERY_TYPES: tuple[DeliveryType, ...] = get_args(DeliveryType)
DELIVERY_LABEL: dict[DeliveryType, str] = {
    "": "Not set",
    "courier": "Our own delivery",
    "shipment": "Shipped",
    "pickup": "Picked up by the contact",
    "other": "Other",
}

DiagnosisRule = Literal["any", "warn", "limit"]
DIAGNOSIS_RULES: tuple[DiagnosisRule, ...] = get_args(DiagnosisRule)
"""How the type's diagnosis list is used: `any` (not used), `warn` (the order check
`diagnoses_allowed` names a code off the list) or `limit` (a code off the list is refused
when the diagnoses are saved)."""

ShipSignature = Literal["", "any", "adult"]
SHIP_SIGNATURES: tuple[ShipSignature, ...] = get_args(ShipSignature)

MessageEvent = Literal["created", "open", "on_hold", "done", "cancelled"]
MESSAGE_EVENTS: tuple[MessageEvent, ...] = get_args(MessageEvent)
EVENT_LABEL: dict[MessageEvent, str] = {
    "created": "Order added",
    "open": "Back to open",
    "on_hold": "Put on hold",
    "done": "Completed",
    "cancelled": "Cancelled",
}

FieldKind = Literal["text", "number", "choice", "yes_no"]
FIELD_KINDS: tuple[FieldKind, ...] = get_args(FieldKind)

MAX_DESCRIPTION = 1000
MAX_LINES = 40
MAX_DIAGNOSES = 300
MAX_PACKAGES = 5
MAX_FIELDS = 40
MAX_CHOICES = 30
MAX_VALUE = 200
MAX_TEMPLATES = 30
MAX_TEMPLATE_BYTES = 10 * 1024 * 1024
MAX_CODES = 200
MAX_MINUTES = 24 * 60
MAX_TAGS = 20
MAX_AI_CONFIGS = 20

_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_SYSTEM = re.compile(r"^[A-Za-z0-9 _.:\-]{1,80}$")


@dataclass(frozen=True, slots=True)
class TypePackage:
    """One package a shipment of the type starts with, in grams and millimetres."""

    weight_grams: int
    length_mm: int = 0
    width_mm: int = 0
    height_mm: int = 0


@dataclass(frozen=True, slots=True)
class OrderTypeRecord:
    tenant_id: UUID
    code: str
    description: str = ""
    position: int = 0
    parent_code: str = ""
    """The type this one is a sub-type of. Empty: a type of its own."""
    delivery_type: DeliveryType = ""
    diagnosis_rule: DiagnosisRule = "any"
    packages: tuple[TypePackage, ...] = ()
    ship_signature: ShipSignature = ""
    updated_at: datetime | None = None
    updated_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class DefaultLine:
    """A line a new order of the type gets. With a branch: only orders of that branch."""

    id: UUID
    tenant_id: UUID
    order_type: str
    code: str
    quantity: int = 1
    branch_id: UUID | None = None
    position: int = 0
    price_type: str = ""
    modifiers: tuple[str, ...] = ()
    created_at: datetime | None = None
    created_by: UUID | None = None
    setup_minutes: int | None = None
    """How long a delivery visit takes to set the item up (t_0086)."""
    pickup_minutes: int | None = None
    exchange_minutes: int | None = None
    vendor_product_id: str = ""
    """The vendor's own number for the item."""
    main: bool = False
    """The type's primary item: at most one line of a branch is."""
    paper_default: bool = False
    """The line the CMN or prescription is made out for by default."""


@dataclass(frozen=True, slots=True)
class TypeTemplate:
    """A PDF that belongs to an order type, kept as a document of `documents`."""

    id: UUID
    tenant_id: UUID
    order_type: str
    title: str
    document_id: UUID
    document_kind: str = "OFRM"
    position: int = 0
    active: bool = True
    created_at: datetime | None = None
    created_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class TypeMessage:
    """The orders template sent for one event of the type's orders. Without `auto_send`
    a person sends it from the order."""

    tenant_id: UUID
    order_type: str
    event: MessageEvent
    template_key: str
    auto_send: bool = False
    updated_at: datetime | None = None
    updated_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class TypeCode:
    """An outside system's code for an order type (a partner feed's own order kind)."""

    tenant_id: UUID
    system: str
    outside_code: str
    order_type: str
    updated_at: datetime | None = None
    updated_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class DeviceField:
    """A device setting the type's orders keep, such as a CPAP pressure."""

    id: UUID
    tenant_id: UUID
    order_type: str
    key: str
    label: str
    kind: FieldKind = "text"
    unit: str = ""
    choices: tuple[str, ...] = ()
    position: int = 0
    active: bool = True
    updated_at: datetime | None = None
    updated_by: UUID | None = None
    default_value: str = ""
    """What a new order's setting starts as (t_0086)."""
    required_on_save: bool = False
    """The order's device settings are not saved without it."""
    required_on_sign: bool = False
    """Needed before the delivery is signed for."""


@dataclass(frozen=True, slots=True)
class DeviceValues:
    """An order's device setting values, by field key. Sealed where they are stored."""

    tenant_id: UUID
    order_id: UUID
    values: Mapping[str, str] = field(default_factory=dict[str, str])
    updated_at: datetime | None = None
    updated_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class AutoMove:
    """A setting-driven status move: an order of the type (empty: every type) in `from`
    moves to `to` once every named check passes. Run by the `run-order-auto-moves` job
    through the order's own move, so the workflow, the history and the checks are the same
    as a person's move."""

    id: UUID
    tenant_id: UUID
    from_status: OrderStatus
    to_status: OrderStatus
    checks: tuple[str, ...]
    order_type: str = ""
    note: str = ""
    active: bool = True
    created_at: datetime | None = None
    created_by: UUID | None = None
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    @property
    def reason(self) -> str:
        said = f": {self.note}" if self.note else ""
        return f"Automatic move set up for this order type{said}"


# ---- cleaning ------------------------------------------------------------------------------


def _choice[T](value: object, options: tuple[T, ...], what: str) -> T:
    for option in options:
        if option == value:
            return option
    raise ValidationError(f"{value} is not a {what}")


def delivery_type_of(value: object) -> DeliveryType:
    return _choice(value or "", DELIVERY_TYPES, "delivery type")


def diagnosis_rule_of(value: object) -> DiagnosisRule:
    return _choice(value or "any", DIAGNOSIS_RULES, "diagnosis rule: use any, warn or limit")


def ship_signature_of(value: object) -> ShipSignature:
    return _choice(value or "", SHIP_SIGNATURES, "signature: use any or adult")


def event_of(value: object) -> MessageEvent:
    return _choice(value, MESSAGE_EVENTS, "message event")


def field_kind_of(value: object) -> FieldKind:
    return _choice(value, FIELD_KINDS, "kind of setting: use text, number, choice or yes_no")


def clean_packages(packages: Sequence[TypePackage]) -> tuple[TypePackage, ...]:
    if len(packages) > MAX_PACKAGES:
        raise ValidationError(f"a type has at most {MAX_PACKAGES} default packages")
    for p in packages:
        if not 1 <= p.weight_grams <= 70000:
            raise ValidationError("a package weighs 1 g to 70 kg")
        if any(not 0 <= side <= 3000 for side in (p.length_mm, p.width_mm, p.height_mm)):
            raise ValidationError("a package side is at most 3 m")
    return tuple(packages)


def clean_record(record: OrderTypeRecord) -> OrderTypeRecord:
    if record.parent_code and record.parent_code == record.code:
        raise ValidationError("a type is not a sub-type of itself")
    if not -9999 <= record.position <= 9999:
        raise ValidationError("the position is from -9999 to 9999")
    description = record.description.strip()
    if len(description) > MAX_DESCRIPTION:
        raise ValidationError(f"the description is at most {MAX_DESCRIPTION} characters")
    return OrderTypeRecord(
        tenant_id=record.tenant_id,
        code=record.code,
        description=description,
        position=record.position,
        parent_code=record.parent_code.strip(),
        delivery_type=delivery_type_of(record.delivery_type),
        diagnosis_rule=diagnosis_rule_of(record.diagnosis_rule),
        packages=clean_packages(record.packages),
        ship_signature=ship_signature_of(record.ship_signature),
        updated_at=record.updated_at,
        updated_by=record.updated_by,
    )


def check_parent(code: str, parent: str, parents: Mapping[str, str]) -> None:
    """A sub-type's parent is never the type itself or one of its own sub-types."""
    seen = {code}
    step = parent
    while step:
        if step in seen:
            raise ValidationError("a type cannot be a sub-type of its own sub-type")
        seen.add(step)
        step = parents.get(step, "")


def clean_line(line: DefaultLine) -> DefaultLine:
    code = clean_code(line.code)
    if not 1 <= line.quantity <= 9999:
        raise ValidationError(f"the quantity for {code} is from 1 to 9999")
    marks = tuple(" ".join(m.split()).upper() for m in line.modifiers if m.strip())
    if len(marks) > 4:
        raise ValidationError(f"{code} can have at most four modifiers")
    return DefaultLine(
        id=line.id,
        tenant_id=line.tenant_id,
        order_type=line.order_type,
        code=code,
        quantity=line.quantity,
        branch_id=line.branch_id,
        position=line.position,
        price_type=line.price_type.strip(),
        modifiers=marks,
        created_at=line.created_at,
        created_by=line.created_by,
        setup_minutes=_minutes(line.setup_minutes, f"the set-up time for {code}"),
        pickup_minutes=_minutes(line.pickup_minutes, f"the pickup time for {code}"),
        exchange_minutes=_minutes(line.exchange_minutes, f"the exchange time for {code}"),
        vendor_product_id=clean_text(line.vendor_product_id, 60),
        main=line.main,
        paper_default=line.paper_default,
    )


def _minutes(value: int | None, what: str) -> int | None:
    if value is None:
        return None
    if not 0 <= value <= MAX_MINUTES:
        raise ValidationError(f"{what} is from 0 to {MAX_MINUTES} minutes")
    return value


def check_main_lines(lines: Sequence[DefaultLine]) -> None:
    """At most one primary line and one CMN or prescription default per branch."""
    for branch in {line.branch_id for line in lines}:
        mine = [line for line in lines if line.branch_id == branch]
        if sum(line.main for line in mine) > 1:
            raise ValidationError("only one default line is the primary item")
        if sum(line.paper_default for line in mine) > 1:
            raise ValidationError("only one default line is the CMN or prescription default")


def lines_for(
    lines: Sequence[DefaultLine],
    order_type: str,
    branch_id: UUID | None,
    present: Sequence[str] = (),
) -> list[DefaultLine]:
    """The default lines a new order gets: the type's lines for every branch, then those
    of the order's branch, each code once and none already on the order."""
    seen = set(present)
    found: list[DefaultLine] = []
    mine = [line for line in lines if line.order_type == order_type and order_type]
    every = sorted((x for x in mine if x.branch_id is None), key=lambda x: x.position)
    own = sorted(
        (x for x in mine if branch_id is not None and x.branch_id == branch_id),
        key=lambda x: x.position,
    )
    for line in (*every, *own):
        if line.code in seen:
            continue
        seen.add(line.code)
        found.append(line)
    return found


def clean_system(value: str) -> str:
    text = " ".join(value.split())
    if not _SYSTEM.match(text):
        raise ValidationError("name the outside system with letters, digits, spaces or - _ . :")
    return text


def clean_outside_code(value: str) -> str:
    text = value.strip()
    if not text or len(text) > 80:
        raise ValidationError("an outside code has 1 to 80 characters")
    return text


def translate(codes: Sequence[TypeCode], value: str, known: Sequence[str]) -> str:
    """The client's order type for a value an outside system sent: the value itself when it
    is one of the client's types, else the one type every mapping of that outside code
    names. Unchanged when no mapping names it, or the mappings disagree: a person decides."""
    text = value.strip()
    if not text or text in known:
        return text
    found = {c.order_type for c in codes if c.outside_code.casefold() == text.casefold()}
    return found.pop() if len(found) == 1 else text


def clean_field(item: DeviceField) -> DeviceField:
    key = item.key.strip().lower()
    if not _KEY.match(key):
        raise ValidationError("a setting key is lower case letters, digits and _, up to 40")
    label = clean_text(item.label, 80)
    if not label:
        raise ValidationError("name the setting")
    kind = field_kind_of(item.kind)
    choices = tuple(dict.fromkeys(clean_text(c, 60) for c in item.choices if c.strip()))
    if kind == "choice" and not choices:
        raise ValidationError(f"list the choices for {label}")
    if kind != "choice" and choices:
        raise ValidationError(f"{label} takes no choices")
    if len(choices) > MAX_CHOICES:
        raise ValidationError(f"{label} has at most {MAX_CHOICES} choices")
    return DeviceField(
        id=item.id,
        tenant_id=item.tenant_id,
        order_type=item.order_type,
        key=key,
        label=label,
        kind=kind,
        unit=clean_text(item.unit, 20),
        choices=choices,
        position=item.position,
        active=item.active,
        updated_at=item.updated_at,
        updated_by=item.updated_by,
        default_value=_field_value(label, kind, choices, item.default_value),
        required_on_save=item.required_on_save,
        required_on_sign=item.required_on_sign,
    )


def _field_value(label: str, kind: FieldKind, choices: Sequence[str], raw: str) -> str:
    text = clean_text(raw, MAX_VALUE)
    if not text:
        return ""
    if kind == "number":
        try:
            float(text)
        except ValueError:
            raise ValidationError(f"{label} is a number") from None
    elif kind == "choice" and text not in choices:
        raise ValidationError(f"choose {label} from its list")
    elif kind == "yes_no" and text not in ("yes", "no"):
        raise ValidationError(f"{label} is yes or no")
    return text


def clean_values(fields: Sequence[DeviceField], values: Mapping[str, str]) -> dict[str, str]:
    """An order's values for the type's active fields. An empty value is left out; a number
    is a number, a choice one of the field's, yes or no for a yes or no field."""
    by_key = {f.key: f for f in fields if f.active}
    found: dict[str, str] = {}
    for key, raw in values.items():
        item = by_key.get(key)
        if item is None:
            raise ValidationError(f"{key} is not a device setting of this order type")
        text = clean_text(raw, MAX_VALUE)
        if not text:
            continue
        if item.kind == "number":
            try:
                float(text)
            except ValueError:
                raise ValidationError(f"{item.label} is a number") from None
        elif item.kind == "choice" and text not in item.choices:
            raise ValidationError(f"choose {item.label} from its list")
        elif item.kind == "yes_no" and text not in ("yes", "no"):
            raise ValidationError(f"{item.label} is yes or no")
        found[key] = text
    for item in by_key.values():
        if item.required_on_save and item.key not in found:
            raise ValidationError(f"{item.label} is needed before the settings are saved")
    return found


def clean_auto_move(move: AutoMove, available: Sequence[str]) -> AutoMove:
    """From open or on hold only (an automatic move never reopens an order), to a status
    the move table allows, once at least one check passes."""
    if move.from_status not in ("open", "on_hold"):
        raise ValidationError("an automatic move starts from Open or On hold")
    if move.to_status not in MOVES[move.from_status]:
        raise ValidationError(
            f"an order does not move from {STATUS_LABEL[move.from_status]}"
            f" to {STATUS_LABEL[move.to_status]}"
        )
    checks = tuple(dict.fromkeys(key.strip() for key in move.checks if key.strip()))
    if not checks:
        raise ValidationError("name at least one check that must pass")
    for key in checks:
        if key not in available:
            raise ValidationError(f"{key} is not an order check that can be used")
    note = clean_text(move.note, 200)
    return AutoMove(
        id=move.id,
        tenant_id=move.tenant_id,
        from_status=move.from_status,
        to_status=move.to_status,
        checks=checks,
        order_type=move.order_type.strip(),
        note=note,
        active=move.active,
        created_at=move.created_at,
        created_by=move.created_by,
        updated_at=move.updated_at,
        updated_by=move.updated_by,
    )


def moves_for(moves: Sequence[AutoMove], order_type: str, status: OrderStatus) -> list[AutoMove]:
    """The active automatic moves from this status for the order's type: the type's own,
    then those for every type."""
    own = [m for m in moves if m.active and m.from_status == status and m.order_type]
    return [m for m in own if m.order_type == order_type] + [
        m for m in moves if m.active and m.from_status == status and not m.order_type
    ]


# ---- the old screen's setup of a type (t_0086) --------------------------------------------

AiConfigKind = Literal["qualification", "documentation"]
AI_CONFIG_KINDS: tuple[AiConfigKind, ...] = get_args(AiConfigKind)
_HTTPS = re.compile(r"^https://[^\s/]+\.[^\s]+$", re.I)


@dataclass(frozen=True, slots=True)
class AiConfig:
    """A rule set an AI employee reads to qualify an order of the type: its name, the
    least score (in per cent) an order needs, and where the rules are written."""

    id: UUID
    name: str
    kind: AiConfigKind = "qualification"
    minimum_percent: int = 0
    rule_url: str = ""
    active: bool = True
    created_at: datetime | None = None
    created_by: UUID | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class TypeSetup:
    """What the old order type screen kept beside the record: tags, the legacy id, the
    billing and claim switches, resupply, the appointment length, the declared value of a
    shipment, the device integrations, the work bucket and compliance days, and the AI
    qualification rules. Tags and the bucket type are codes of the `order_tag` and
    `order_bucket_type` lists; the bucket line is a bucket of the order desk."""

    tags: tuple[str, ...] = ()
    legacy_id: str = ""
    skip_billing_validation: bool = False
    skip_insurance_claim: bool = False
    resupply_enabled: bool = False
    appointment_minutes: int | None = None
    declared_value_cents: int = 0
    pap_enabled: bool = False
    ft_validation: bool = False
    bucket_type: str = ""
    bucket_id: UUID | None = None
    compliance_days: int | None = None
    ai_configs: tuple[AiConfig, ...] = ()
    updated_at: datetime | None = None
    updated_by: UUID | None = None


def ai_config_kind_of(value: object) -> AiConfigKind:
    return _choice(value, AI_CONFIG_KINDS, "kind of AI config")


def clean_ai_config(config: AiConfig) -> AiConfig:
    name = clean_text(config.name, 80)
    if not name:
        raise ValidationError("name the AI config")
    if not 0 <= config.minimum_percent <= 100:
        raise ValidationError("the minimum qualification is from 0 to 100 per cent")
    url = config.rule_url.strip()
    if url and (len(url) > 300 or not _HTTPS.match(url)):
        raise ValidationError("the rule URL starts with https://")
    return replace(config, name=name, kind=ai_config_kind_of(config.kind), rule_url=url)


def clean_setup(setup: TypeSetup) -> TypeSetup:
    tags = tuple(dict.fromkeys(t.strip() for t in setup.tags if t.strip()))
    if len(tags) > MAX_TAGS:
        raise ValidationError(f"a type has at most {MAX_TAGS} tags")
    minutes = setup.appointment_minutes
    if minutes is not None and not 5 <= minutes <= MAX_MINUTES:
        raise ValidationError(f"an appointment is 5 to {MAX_MINUTES} minutes")
    if not 0 <= setup.declared_value_cents <= 10_000_000:
        raise ValidationError("the declared value is at most $100,000")
    if setup.compliance_days is not None and not 1 <= setup.compliance_days <= 3650:
        raise ValidationError("compliance days are from 1 to 3650")
    if len(setup.ai_configs) > MAX_AI_CONFIGS:
        raise ValidationError(f"a type has at most {MAX_AI_CONFIGS} AI configs")
    configs = tuple(clean_ai_config(c) for c in setup.ai_configs)
    if len({c.id for c in configs}) != len(configs):
        raise ValidationError("an AI config is given twice")
    return replace(
        setup,
        tags=tags,
        legacy_id=clean_text(setup.legacy_id, 40),
        bucket_type=setup.bucket_type.strip(),
        ai_configs=configs,
    )


# ---- a type's profile, legacy statuses and imported drafts (t_0095) ------------------------

Urgency = Literal["", "routine", "urgent", "stat"]
URGENCIES: tuple[Urgency, ...] = get_args(Urgency)
ServiceKind = Literal["", "equipment", "service"]
SERVICE_KINDS: tuple[ServiceKind, ...] = get_args(ServiceKind)
SERVICE_KIND_LABEL: dict[ServiceKind, str] = {
    "": "Not set",
    "equipment": "Physical equipment",
    "service": "Service or procedure",
}
CLAIM_ROUTES: tuple[str, ...] = (
    "",
    "clearinghouse",
    "portal",
    "paper_hcfa",
    "specialized_invoice",
    "manual_review",
)
"""The route codes of billing's claim routing matrix. A type's route is a link a person
reads; billing never reads it."""


@dataclass(frozen=True, slots=True)
class TypeProfile:
    """Optional facts of a type beside its setup: how urgent its orders usually are,
    whether it is physical equipment or a service, the days it is in use, and the claim
    route its claims usually take. Every field empty: never set, and nothing changes."""

    urgency: Urgency = ""
    service_kind: ServiceKind = ""
    effective_from: date | None = None
    effective_to: date | None = None
    claim_route: str = ""
    updated_at: datetime | None = None
    updated_by: UUID | None = None


def urgency_of(value: object) -> Urgency:
    return _choice(value or "", URGENCIES, "urgency")


def service_kind_of(value: object) -> ServiceKind:
    return _choice(value or "", SERVICE_KINDS, "service or equipment choice")


def claim_route_of(value: object) -> str:
    return _choice(str(value or "").strip(), CLAIM_ROUTES, "claim route")


def clean_profile(profile: TypeProfile) -> TypeProfile:
    if (
        profile.effective_from is not None
        and profile.effective_to is not None
        and profile.effective_to < profile.effective_from
    ):
        raise ValidationError("the type's last day is on or after its first day")
    return replace(
        profile,
        urgency=urgency_of(profile.urgency),
        service_kind=service_kind_of(profile.service_kind),
        claim_route=claim_route_of(profile.claim_route),
    )


def in_effect(profile: TypeProfile, day: date) -> bool:
    """Whether the type is in use on the day: no dates means always. A type whose last day
    has passed is an expired configuration."""
    if profile.effective_from is not None and day < profile.effective_from:
        return False
    return not (profile.effective_to is not None and day > profile.effective_to)


MAX_LEGACY_STATUS = 80
LegacyTarget = Literal["", "open", "on_hold", "done", "cancelled"]


@dataclass(frozen=True, slots=True)
class LegacyStatus:
    """A status of the existing product's orders and the status it maps to. Empty: not
    mapped yet. The original status is kept as written; nothing imposes a sequence."""

    legacy_status: str
    order_status: LegacyTarget = ""
    note: str = ""
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    @property
    def key(self) -> str:
        return status_key(self.legacy_status)


def status_key(value: str) -> str:
    return " ".join(value.split()).casefold()


def legacy_target_of(value: object) -> LegacyTarget:
    text = str(value or "").strip()
    if text and text not in STATUSES:
        raise ValidationError(f"{text[:40]} is not an order status")
    return _choice(text, get_args(LegacyTarget), "order status")


def clean_legacy_status(entry: LegacyStatus) -> LegacyStatus:
    label = " ".join(entry.legacy_status.split())
    if not label:
        raise ValidationError("name the existing product's status")
    if len(label) > MAX_LEGACY_STATUS:
        raise ValidationError(f"a status is at most {MAX_LEGACY_STATUS} characters")
    return replace(
        entry,
        legacy_status=label,
        order_status=legacy_target_of(entry.order_status),
        note=clean_text(entry.note, 500),
    )


def mapped_status(entries: Sequence[LegacyStatus], legacy_status: str) -> OrderStatus | None:
    """The status a legacy status maps to, or None when it is not mapped."""
    key = status_key(legacy_status)
    found = next((e for e in entries if e.key == key), None)
    if found is None or not found.order_status:
        return None
    status: OrderStatus = found.order_status
    return status


ImportKind = Literal["order_type", "ai_config"]
IMPORT_KINDS: tuple[ImportKind, ...] = get_args(ImportKind)
ImportState = Literal["draft", "accepted", "dismissed"]
IMPORT_STATES: tuple[ImportState, ...] = get_args(ImportState)


@dataclass(frozen=True, slots=True)
class TypeImport:
    """An order type or an AI config loaded from the existing product, kept as a draft
    with where it came from until a person accepts or dismisses it. Accepting never
    overwrites a type or a config that is already there."""

    id: UUID
    tenant_id: UUID
    kind: ImportKind
    legacy_id: str
    created_at: datetime
    code: str = ""
    name: str = ""
    data: Mapping[str, Any] = field(default_factory=dict[str, Any], hash=False)
    source: str = "legacy"
    provenance: Mapping[str, Any] = field(default_factory=dict[str, Any], hash=False)
    state: ImportState = "draft"
    result: str = ""
    decided_at: datetime | None = None
    decided_by: UUID | None = None


def import_state_of(value: object) -> ImportState:
    return _choice(value, IMPORT_STATES, "import state")


def import_kind_of(value: object) -> ImportKind:
    return _choice(value, IMPORT_KINDS, "import kind")
