"""The audit log without its tenant-wide lock (audit-design §4, §17 step 1).

Until now every entry took a transaction advisory lock to extend one hash chain (t_0004), so
two saves that each wrote an entry waited for each other. Now:

- The old table becomes `audit_entry_v1`, frozen: its chain trigger is gone and INSERT,
  UPDATE, DELETE and TRUNCATE are refused. Its rows and hashes are untouched, so
  `verify_chain` still checks it and ends on the same head hash as before.
- A new `audit_entry`, partitioned by month on `occurred_at`, is a plain insert: `id` from
  the app, `seq` from an identity (display order only), `txid` of the writing transaction.
  No chain columns, no lock, no reads of other rows. Sealing comes in step 2.
- Every old row is copied in with `seq` = its `chain_seq`; new entries continue above.
- UPDATE, DELETE and TRUNCATE are refused by triggers, also on each partition. Row triggers
  are inherited by partitions; TRUNCATE triggers are not, so
  `audit_entry_ensure_partitions` gives each partition it makes its own. It makes the
  default partition and the current month plus `months_ahead` months; the fleet runner calls
  it on every release.

Forward-only.

Revision ID: t_0116
Revises: t_0115
Create Date: 2026-12-15
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0116"
down_revision: str | None = "t_0115"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# No % in the SQL: the driver reads it as a placeholder.
_SQL = r"""
ALTER TABLE public.audit_entry RENAME TO audit_entry_v1;
ALTER TABLE public.audit_entry_v1 RENAME CONSTRAINT audit_entry_pkey TO audit_entry_v1_pkey;
ALTER INDEX public.audit_entry_time_idx RENAME TO audit_entry_v1_time_idx;
ALTER INDEX public.audit_entry_target_idx RENAME TO audit_entry_v1_target_idx;
ALTER INDEX public.audit_entry_target_seq_idx RENAME TO audit_entry_v1_target_seq_idx;
ALTER INDEX public.audit_entry_actor_idx RENAME TO audit_entry_v1_actor_idx;
DROP TRIGGER audit_entry_chain ON public.audit_entry_v1;
DROP FUNCTION public.audit_entry_chain();
CREATE TRIGGER audit_entry_v1_no_insert BEFORE INSERT ON public.audit_entry_v1
    FOR EACH STATEMENT EXECUTE FUNCTION public.audit_entry_refuse();

CREATE TABLE public.audit_entry (
    id uuid NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    txid xid8 NOT NULL DEFAULT pg_current_xact_id(),
    occurred_at timestamptz NOT NULL DEFAULT now(),
    actor_kind text NOT NULL CONSTRAINT audit_entry_actor_kind
        CHECK (actor_kind IN ('user', 'staff', 'system')),
    actor_id uuid,
    action text NOT NULL CONSTRAINT audit_entry_action CHECK (action ~ '^[a-z][a-z0-9_.]{0,95}$'),
    target_type text NOT NULL DEFAULT '' CONSTRAINT audit_entry_target_type
        CHECK (length(target_type) <= 64),
    target_id text NOT NULL DEFAULT '' CONSTRAINT audit_entry_target_id
        CHECK (length(target_id) <= 128),
    detail jsonb NOT NULL DEFAULT '{}'::jsonb CONSTRAINT audit_entry_detail
        CHECK (jsonb_typeof(detail) = 'object' AND length(detail::text) <= 4000),
    PRIMARY KEY (id, occurred_at)
) PARTITION BY RANGE (occurred_at);
CREATE INDEX audit_entry_time_idx ON public.audit_entry (occurred_at);
CREATE INDEX audit_entry_seq_idx ON public.audit_entry (seq);
CREATE INDEX audit_entry_target_seq_idx ON public.audit_entry (target_type, target_id, seq);
CREATE INDEX audit_entry_actor_idx ON public.audit_entry (actor_id, seq);

CREATE TRIGGER audit_entry_no_update BEFORE UPDATE OR DELETE ON public.audit_entry
    FOR EACH ROW EXECUTE FUNCTION public.audit_entry_refuse();
CREATE TRIGGER audit_entry_no_truncate BEFORE TRUNCATE ON public.audit_entry
    FOR EACH STATEMENT EXECUTE FUNCTION public.audit_entry_refuse();

CREATE FUNCTION public.audit_entry_ensure_partitions(months_ahead integer) RETURNS void
LANGUAGE plpgsql
SET search_path = pg_catalog, public
AS $$
DECLARE
    first date := date_trunc('month', now() AT TIME ZONE 'UTC')::date;
    start date;
    name text;
BEGIN
    -- i = -1 is the default partition; 0 is this month (UTC).
    FOR i IN -1..months_ahead LOOP
        start := first + make_interval(months => greatest(i, 0));
        name := CASE WHEN i < 0 THEN 'audit_entry_default'
                     ELSE 'audit_entry_' || to_char(start, 'YYYY_MM') END;
        CONTINUE WHEN to_regclass('public.' || name) IS NOT NULL;
        IF i < 0 THEN
            EXECUTE 'CREATE TABLE public.' || quote_ident(name)
                || ' PARTITION OF public.audit_entry DEFAULT';
        ELSE
            -- shortcut: raises if the default partition already holds rows of this month;
            -- with 12 months made ahead on every release it does not. Move them if it ever does.
            EXECUTE 'CREATE TABLE public.' || quote_ident(name)
                || ' PARTITION OF public.audit_entry FOR VALUES FROM ('
                || quote_literal(start::text || ' 00:00+00') || ') TO ('
                || quote_literal((start + interval '1 month')::date::text || ' 00:00+00') || ')';
        END IF;
        -- TRUNCATE triggers are not inherited from the parent.
        EXECUTE 'CREATE TRIGGER audit_entry_no_truncate BEFORE TRUNCATE ON public.'
            || quote_ident(name)
            || ' FOR EACH STATEMENT EXECUTE FUNCTION public.audit_entry_refuse()';
    END LOOP;
END
$$;
REVOKE EXECUTE ON FUNCTION public.audit_entry_ensure_partitions(integer) FROM PUBLIC;

SELECT public.audit_entry_ensure_partitions(12);

-- The months above exist first, so this month's old rows go to their partition and older
-- ones to the default partition.
INSERT INTO public.audit_entry
    (id, seq, occurred_at, actor_kind, actor_id, action, target_type, target_id, detail)
OVERRIDING SYSTEM VALUE
SELECT gen_random_uuid(), chain_seq, occurred_at, actor_kind, actor_id, action, target_type,
       target_id, detail
FROM public.audit_entry_v1 ORDER BY chain_seq;
SELECT setval(
    pg_get_serial_sequence('public.audit_entry', 'seq'),
    coalesce((SELECT max(chain_seq) FROM public.audit_entry_v1), 0) + 1,
    false
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
