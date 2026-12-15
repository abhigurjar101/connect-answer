"""Old audit entries in their own months; the default partition kept empty (audit step 1).

t_0116 copied entries made before it into the default partition when their month had no
partition. Adding a month later must then scan that partition while it locks the audit
log, and fails outright once the default partition holds rows of the month being added.
Now:

- `audit_entry_ensure_partitions(months_ahead, since)` also makes the months from `since`
  (default: this month), so old months get partitions of their own.
- The default partition's rows move into those months: it is detached, the months from its
  oldest row on are made with a new empty default partition, the rows are inserted back
  unchanged (id, seq, txid and every value), the counts are compared, and the detached
  table is dropped. Entries after 12 months ahead go back to the new default partition.

Forward-only.

Revision ID: t_0117
Revises: t_0116
Create Date: 2026-12-15
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0117"
down_revision: str | None = "t_0116"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# No % in the SQL: the driver reads it as a placeholder.
_SQL = r"""
DROP FUNCTION public.audit_entry_ensure_partitions(integer);

CREATE FUNCTION public.audit_entry_ensure_partitions(months_ahead integer, since date DEFAULT NULL)
RETURNS void
LANGUAGE plpgsql
SET search_path = pg_catalog, public
AS $$
DECLARE
    this_month date := date_trunc('month', now() AT TIME ZONE 'UTC')::date;
    start date := least(coalesce(date_trunc('month', since)::date, this_month), this_month);
    name text;
BEGIN
    IF to_regclass('public.audit_entry_default') IS NULL THEN
        CREATE TABLE public.audit_entry_default PARTITION OF public.audit_entry DEFAULT;
        -- TRUNCATE triggers are not inherited from the parent.
        CREATE TRIGGER audit_entry_no_truncate BEFORE TRUNCATE ON public.audit_entry_default
            FOR EACH STATEMENT EXECUTE FUNCTION public.audit_entry_refuse();
    END IF;
    -- One partition per month (UTC), from `since` (or this month) to months_ahead ahead.
    WHILE start <= (this_month + make_interval(months => months_ahead))::date LOOP
        name := 'audit_entry_' || to_char(start, 'YYYY_MM');
        IF to_regclass('public.' || name) IS NULL THEN
            -- shortcut: raises if the default partition already holds rows of this month;
            -- the fleet keeps 12 months ahead on every release, so it does not. Move them
            -- as this migration does if it ever does.
            EXECUTE 'CREATE TABLE public.' || quote_ident(name)
                || ' PARTITION OF public.audit_entry FOR VALUES FROM ('
                || quote_literal(start::text || ' 00:00+00') || ') TO ('
                || quote_literal((start + interval '1 month')::date::text || ' 00:00+00') || ')';
            EXECUTE 'CREATE TRIGGER audit_entry_no_truncate BEFORE TRUNCATE ON public.'
                || quote_ident(name)
                || ' FOR EACH STATEMENT EXECUTE FUNCTION public.audit_entry_refuse()';
        END IF;
        start := (start + interval '1 month')::date;
    END LOOP;
END
$$;
REVOKE EXECUTE ON FUNCTION public.audit_entry_ensure_partitions(integer, date) FROM PUBLIC;

DO $$
DECLARE
    held bigint;
    moved bigint;
    oldest date;
BEGIN
    SELECT count(*), min(occurred_at AT TIME ZONE 'UTC')::date INTO held, oldest
        FROM public.audit_entry_default;
    IF held = 0 THEN
        RETURN;
    END IF;
    ALTER TABLE public.audit_entry DETACH PARTITION public.audit_entry_default;
    ALTER TABLE public.audit_entry_default RENAME TO audit_entry_default_moving;
    PERFORM public.audit_entry_ensure_partitions(12, oldest);
    INSERT INTO public.audit_entry
        (id, seq, txid, occurred_at, actor_kind, actor_id, action, target_type, target_id,
         detail)
    OVERRIDING SYSTEM VALUE
    SELECT id, seq, txid, occurred_at, actor_kind, actor_id, action, target_type, target_id,
           detail
    FROM public.audit_entry_default_moving;
    GET DIAGNOSTICS moved = ROW_COUNT;
    IF moved <> held THEN
        RAISE EXCEPTION USING MESSAGE =
            'audit entries moved ' || moved || ' of ' || held || '; nothing changed';
    END IF;
    DROP TABLE public.audit_entry_default_moving;
END
$$;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
