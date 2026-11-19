"""The organization's audit log: hash-chained and insert-only (blueprint identity facts).

Each entry carries `chain_seq` (1, 2, 3 ... with no gaps), `prev_hash` (the previous
entry's hash; 32 zero bytes for the first) and `entry_hash`:

    entry_hash = sha256(prev_hash || utf8(canonical))
    canonical  = chain_seq, occurred_at (UTC, microseconds, "Z"), actor_kind, actor_id,
                 action, target_type, target_id, detail (jsonb text), joined by U+001F

The database assigns all three in a BEFORE INSERT trigger, under a transaction advisory
lock, so the application cannot write a wrong hash or fork the chain. Updates, deletes and
TRUNCATE are refused by triggers for every role, the owner included; the migration runner
also revokes them from the app roles. Changing an entry, or removing one, breaks every hash
after it, which `connect.platform.audit.verify_chain` finds.

A hash chain alone does not stop someone who can disable triggers and rewrite the whole
chain; comparing the head with a copy kept elsewhere does. Detail never holds secrets or
PHI: ids and short labels only.

Revision ID: t_0004
Revises: t_0003
Create Date: 2026-11-21
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0004"
down_revision: str | None = "t_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = r"""
CREATE TABLE public.audit_entry (
    chain_seq bigint PRIMARY KEY,
    occurred_at timestamptz NOT NULL,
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
    prev_hash bytea NOT NULL CONSTRAINT audit_entry_prev_hash CHECK (length(prev_hash) = 32),
    entry_hash bytea NOT NULL CONSTRAINT audit_entry_entry_hash CHECK (length(entry_hash) = 32)
);
CREATE INDEX audit_entry_time_idx ON public.audit_entry (occurred_at);
CREATE INDEX audit_entry_target_idx ON public.audit_entry (target_type, target_id);

-- The text that is hashed. Kept in one function so the trigger and the checks agree; the
-- Python verifier rebuilds it from the columns independently.
CREATE FUNCTION public.audit_entry_canonical(
    seq bigint, at timestamptz, kind text, actor uuid, act text,
    ttype text, tid text, info jsonb
) RETURNS text
-- Not STRICT: a system entry has no actor, and must still be hashed.
LANGUAGE sql IMMUTABLE
SET search_path = pg_catalog
AS $$
    SELECT concat_ws(
        chr(31),
        seq::text,
        to_char(at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
        kind,
        coalesce(actor::text, ''),
        act,
        ttype,
        tid,
        info::text
    )
$$;

CREATE FUNCTION public.audit_entry_chain() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, public
AS $$
DECLARE
    last_seq bigint;
    last_hash bytea;
BEGIN
    -- One writer at a time, so two transactions never take the same place in the chain.
    PERFORM pg_advisory_xact_lock(hashtext('public.audit_entry'));
    SELECT chain_seq, entry_hash INTO last_seq, last_hash
        FROM public.audit_entry ORDER BY chain_seq DESC LIMIT 1;
    NEW.chain_seq := coalesce(last_seq, 0) + 1;
    NEW.prev_hash := coalesce(last_hash, '\x0000000000000000000000000000000000000000000000000000000000000000'::bytea);
    NEW.occurred_at := coalesce(NEW.occurred_at, now());
    -- Microseconds are what the canonical text keeps; store exactly that.
    NEW.occurred_at := date_trunc('microseconds', NEW.occurred_at);
    NEW.entry_hash := sha256(
        NEW.prev_hash || convert_to(
            public.audit_entry_canonical(
                NEW.chain_seq, NEW.occurred_at, NEW.actor_kind, NEW.actor_id, NEW.action,
                NEW.target_type, NEW.target_id, NEW.detail
            ),
            'UTF8'
        )
    );
    RETURN NEW;
END
$$;

CREATE FUNCTION public.audit_entry_refuse() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'audit entries cannot be changed or removed'
        USING ERRCODE = 'insufficient_privilege';
END
$$;

CREATE TRIGGER audit_entry_chain BEFORE INSERT ON public.audit_entry
    FOR EACH ROW EXECUTE FUNCTION public.audit_entry_chain();
CREATE TRIGGER audit_entry_no_update BEFORE UPDATE OR DELETE ON public.audit_entry
    FOR EACH ROW EXECUTE FUNCTION public.audit_entry_refuse();
CREATE TRIGGER audit_entry_no_truncate BEFORE TRUNCATE ON public.audit_entry
    FOR EACH STATEMENT EXECUTE FUNCTION public.audit_entry_refuse();
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
