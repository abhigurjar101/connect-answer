"""Fixes from the review of the Intake employee.

Patient links (D1, D2, D9): `intake_link_guards` keeps, per order, the wrong dates of birth
given on its patient links and when the patient sent the feedback. A request holds the row
FOR UPDATE, so parallel requests are counted one after the other. Five wrong tries in a row
lock the links for 30 minutes; fifteen in a day lock them until staff send a new link. The
old `wrong_birth_date:N` marks on `intake_cases` are no longer read.

Storage (B3, C5, E1): indexes for the compliance requests, orders by age, the expiry check
and the cases of a fax; foreign keys from `case_id` in the t_0014 to t_0016 tables to
`intake_cases`; and `intake_orders.private_sealed`, where an order's diagnoses, item notes
and details are now sealed.

Revision ID: t_0017
Revises: t_0016
Create Date: 2026-11-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0017"
down_revision: str | None = "t_0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# ---- patient links: wrong dates of birth and the feedback (D1, D2, D9) ----------------
_LINK_GUARDS = """
CREATE TABLE public.intake_link_guards (
    tenant_id uuid NOT NULL,
    case_id uuid NOT NULL REFERENCES public.intake_cases (id),
    wrong integer NOT NULL DEFAULT 0 CONSTRAINT intake_link_guards_wrong CHECK (wrong >= 0),
    today integer NOT NULL DEFAULT 0 CONSTRAINT intake_link_guards_today CHECK (today >= 0),
    day_started timestamptz,
    locked_until timestamptz,
    blocked boolean NOT NULL DEFAULT false,
    feedback_at timestamptz,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, case_id)
);
"""

# ---- indexes for the work list, compliance and the expiry check (B3, C5) -------------------
# The compliance monitor reads requests by kind, newest first; it and the authorization end
# check read orders in the order they were made; the expiry check reads only orders with an
# end date not yet alerted (the same predicate as `expiring_orders`); the fax screens read
# the cases of a fax.
_INDEXES = """
CREATE INDEX IF NOT EXISTS intake_messages_kind_idx
    ON public.intake_messages (tenant_id, kind, created_at DESC);
CREATE INDEX IF NOT EXISTS intake_orders_recent_idx
    ON public.intake_orders (tenant_id, created_at);
CREATE INDEX IF NOT EXISTS intake_orders_expiring_idx
    ON public.intake_orders (tenant_id, authorization_expires)
    WHERE authorization_expires <> '' AND expiry_alerted IS FALSE;
CREATE INDEX IF NOT EXISTS intake_cases_fax_idx ON public.intake_cases (tenant_id, fax_id);
"""

# ---- foreign keys on case_id in the tables of t_0014 to t_0016 (C5) ------------------------
# Cases are never deleted, so no row should point at a missing case. Each key is added
# NOT VALID, which checks every new or changed row at once without reading the table.
# It is then validated only when no existing row points at a missing case; otherwise it
# stays NOT VALID (still enforced for new rows) and a notice names the table, so the
# migration never fails on old rows. No ON DELETE CASCADE: these rows are the record of
# what was sent, signed and paid.
_CASE_TABLES = (
    "intake_messages",
    "intake_signatures",
    "intake_appointments",
    "intake_payments",
    "intake_authorizations",
    "intake_authorization_log",
)
_CASE_FKS = "".join(
    f"""
ALTER TABLE public.{table} ADD CONSTRAINT {table}_case_fk
    FOREIGN KEY (case_id) REFERENCES public.intake_cases (id) NOT VALID;
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM public.{table} AS t
        WHERE NOT EXISTS (SELECT 1 FROM public.intake_cases AS c WHERE c.id = t.case_id)
    ) THEN
        RAISE NOTICE '{table} has rows for a missing case: {table}_case_fk left NOT VALID';
    ELSE
        ALTER TABLE public.{table} VALIDATE CONSTRAINT {table}_case_fk;
    END IF;
END
$$;
"""
    for table in _CASE_TABLES
)

# ---- order details sealed (E1) --------------------------------------------------------------
# The items' diagnoses and notes and the order's details (the scheduling and delivery
# instructions and the delivery address among them) move into one sealed column. Orders
# saved before keep them in `items` and `details`, which stay readable; the next save of
# such an order seals them and blanks the plain columns.
_ORDER_SEALED = """
ALTER TABLE public.intake_orders ADD COLUMN private_sealed bytea;
"""

_SQL = _LINK_GUARDS + _INDEXES + _CASE_FKS + _ORDER_SEALED


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
