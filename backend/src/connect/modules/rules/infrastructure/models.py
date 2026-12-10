"""Rule set tables. They live in the tenant's own database.

Until wave 2, step 2 the rule sets were Intake's `intake_rule_sets` (t_0028 renamed it). A
rule set names its owner module, kind and scope (keys and values, with one text of them
for the keys and indexes); no module's table points into it and it points into none.
"""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, Boolean, Date, DateTime, Identity, Integer, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class RuleSetRow(Base):
    __tablename__ = "rules_rule_sets"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    owner: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    scope: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    scope_key: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    body: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_by: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    approved_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    retired_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    retire_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class RuleHistoryRow(Base):
    """One change to a rule set. Only ever added."""

    __tablename__ = "rules_rule_set_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    rule_set_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    # Filled by the database, so two lines written in the same instant keep their order.
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_employee: Mapped[str] = mapped_column(Text, nullable=False, default="")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")


class CheckSwitchesRow(Base):
    """An organization's safety switches and starter pack review (t_0089). An organization
    made after the change has no row: both switches on."""

    __tablename__ = "rules_check_switches"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    mandatory_lock: Mapped[bool] = mapped_column(Boolean, nullable=False)
    payer_adds: Mapped[bool] = mapped_column(Boolean, nullable=False)
    starter: Mapped[str] = mapped_column(Text, nullable=False)
    reviewed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class CheckChoiceRow(Base):
    """A check the Check Studio switches on for an item code (HCPCS)."""

    __tablename__ = "rules_check_choices"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    check_key: Mapped[str] = mapped_column(Text, nullable=False)
    order_check: Mapped[str] = mapped_column(Text, nullable=False)
    hcpcs: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    cloned_from: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")


class CheckLevelRow(Base):
    """A level the Check Studio keeps for a check no existing setting holds (t_0096)."""

    __tablename__ = "rules_check_levels"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    check_key: Mapped[str] = mapped_column(Text, primary_key=True)
    severity: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class CheckHistoryRow(Base):
    """One change made in the Check Studio. Only ever added."""

    __tablename__ = "rules_check_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    check_key: Mapped[str] = mapped_column(Text, nullable=False, default="")
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class CheckRunRow(Base):
    """One run of an order's checks with the versions it used (t_0104). Only ever added."""

    __tablename__ = "rules_check_runs"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    claim_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    trigger: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="")
    lines: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    pins: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reevaluation_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")


class ReevaluationRow(Base):
    """A re-evaluation of open orders after a change (t_0104). It reports only."""

    __tablename__ = "rules_reevaluations"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    scope: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    rule_set_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    check_key: Mapped[str] = mapped_column(Text, nullable=False, default="")
    started_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    scanned: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    limited: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    orders: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    error: Mapped[str] = mapped_column(Text, nullable=False, default="")


class FeatureSwitchRow(Base):
    """A switch of the organization that changes what an existing check does (t_0107).

    No row: off. Each one is new, and off for every organization until a person switches
    it on after a preview."""

    __tablename__ = "rules_feature_switches"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    on: Mapped[bool] = mapped_column(Boolean, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
