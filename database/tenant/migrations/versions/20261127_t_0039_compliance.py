"""Compliance (wave 5, step 2): monitored devices, daily usage, evaluations, history and
settings.

New tables, all named for the module; nothing moves from Intake, whose monitor of papers
about to expire keeps no usage records:

- `compliance_devices`: a delivered item of an order (no key into `orders`) used by a
  contact, watched from its setup day; its serial and the device maker's references are
  sealed. One live device per order and item code.
- `compliance_usage`: one row per device and day (minutes of use, where it came from, when
  it was received); a day given again replaces the one kept.
- `compliance_windows`: each evaluation that changed, with the rule set and version used,
  the window, the days required and met, the result and its inputs. Only ever added.
- `compliance_device_history`: every status move. Only ever added.
- `compliance_settings`: coaching messages (off by default) and "Needs you" items.

`workqueue_items` may now be raised by compliance. Forward-only.

Revision ID: t_0039
Revises: t_0038
Create Date: 2026-11-27
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0039"
down_revision: str | None = "t_0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUSES = "('monitoring', 'at_risk', 'met', 'not_met', 'ended')"

_SQL = f"""
CREATE TABLE public.compliance_devices (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    order_id uuid NOT NULL,
    item_code text NOT NULL,
    branch_id uuid,
    setup_on date NOT NULL,
    status text NOT NULL CONSTRAINT compliance_devices_status CHECK (status IN {_STATUSES}),
    status_reason text NOT NULL DEFAULT '',
    serial_sealed bytea,
    patient_reference_sealed bytea,
    device_reference_sealed bytea,
    has_device_reference boolean NOT NULL DEFAULT false,
    fetched_through date,
    met_on date,
    alerted_status text NOT NULL DEFAULT '',
    coached_at timestamptz,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    source text NOT NULL
        CONSTRAINT compliance_devices_source CHECK (source IN ('person', 'legacy')),
    legacy_id text,
    CONSTRAINT compliance_devices_fetched CHECK (fetched_through IS NULL
        OR fetched_through >= setup_on - 1),
    CONSTRAINT compliance_devices_ended CHECK (status <> 'ended' OR status_reason <> ''),
    CONSTRAINT compliance_devices_reference
        CHECK (has_device_reference = (device_reference_sealed IS NOT NULL))
);
CREATE UNIQUE INDEX compliance_devices_one_live
    ON public.compliance_devices (tenant_id, order_id, item_code) WHERE status <> 'ended';
CREATE INDEX compliance_devices_status_idx
    ON public.compliance_devices (tenant_id, status, setup_on);
CREATE INDEX compliance_devices_contact_idx ON public.compliance_devices (tenant_id, contact_id);

CREATE TABLE public.compliance_usage (
    device_id uuid NOT NULL REFERENCES public.compliance_devices (id),
    day date NOT NULL,
    tenant_id uuid NOT NULL,
    minutes integer NOT NULL CONSTRAINT compliance_usage_minutes CHECK (minutes BETWEEN 0 AND 1440),
    source text NOT NULL
        CONSTRAINT compliance_usage_source CHECK (source IN ('vendor', 'manual', 'legacy')),
    received_at timestamptz NOT NULL,
    CONSTRAINT compliance_usage_pkey PRIMARY KEY (device_id, day)
);

CREATE TABLE public.compliance_windows (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    device_id uuid NOT NULL REFERENCES public.compliance_devices (id),
    evaluated_at timestamptz NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    result text NOT NULL
        CONSTRAINT compliance_windows_result
        CHECK (result IN ('monitoring', 'at_risk', 'met', 'not_met')),
    window_start date NOT NULL,
    window_end date NOT NULL,
    days_required integer NOT NULL CONSTRAINT compliance_windows_required CHECK (days_required >= 1),
    days_met integer NOT NULL CONSTRAINT compliance_windows_met CHECK (days_met >= 0),
    rule_set_id uuid,
    rule_version integer NOT NULL DEFAULT 0,
    inputs jsonb NOT NULL,
    CONSTRAINT compliance_windows_order CHECK (window_start <= window_end),
    CONSTRAINT compliance_windows_fits CHECK (days_met <= window_end - window_start + 1),
    CONSTRAINT compliance_windows_met_enough CHECK (result <> 'met' OR days_met >= days_required)
);
CREATE INDEX compliance_windows_device_idx
    ON public.compliance_windows (tenant_id, device_id, evaluated_at, seq);

CREATE TABLE public.compliance_device_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    device_id uuid NOT NULL REFERENCES public.compliance_devices (id),
    at timestamptz NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    from_status text,
    to_status text NOT NULL
        CONSTRAINT compliance_device_history_to CHECK (to_status IN {_STATUSES}),
    origin text NOT NULL
        CONSTRAINT compliance_device_history_origin CHECK (origin IN ('person', 'system')),
    by_user uuid,
    reason text NOT NULL DEFAULT ''
);
CREATE INDEX compliance_device_history_idx
    ON public.compliance_device_history (tenant_id, device_id, at, seq);

CREATE TABLE public.compliance_settings (
    tenant_id uuid PRIMARY KEY,
    coaching boolean NOT NULL DEFAULT false,
    alerts boolean NOT NULL DEFAULT true,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

CREATE FUNCTION public.compliance_kept() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'this record cannot be changed' USING ERRCODE = 'restrict_violation';
END;
$$;
CREATE TRIGGER compliance_windows_kept
    BEFORE UPDATE OR DELETE ON public.compliance_windows
    FOR EACH ROW EXECUTE FUNCTION public.compliance_kept();
CREATE TRIGGER compliance_device_history_kept
    BEFORE UPDATE OR DELETE ON public.compliance_device_history
    FOR EACH ROW EXECUTE FUNCTION public.compliance_kept();

ALTER TABLE public.workqueue_items DROP CONSTRAINT workqueue_items_source;
ALTER TABLE public.workqueue_items ADD CONSTRAINT workqueue_items_source
    CHECK (source IN ('person', 'intake', 'orders', 'scheduling', 'inventory', 'billing',
                      'resupply', 'compliance', 'legacy'));
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
