"""Time-limited support access: Connect Answer staff ask an organization for access for a
number of hours, with a reason; the organization's administrator approves it, or approved
it ahead of time, and it ends on its own (or earlier, when either side ends it).

- `support_access_preapprovals`: an organization's standing yes, for up to so many hours a
  time, until a date, optionally for one staff address only. Written only by the
  organization's own people; staff read it.
- `support_access_grants`: each request, its decision and when the access ends. Staff ask
  (state `requested`, or `approved` straight away when a standing yes covers it); only the
  organization decides; the organization or the staff member may end it early. A trigger keeps who asked, for how long
  and why unchanged, allows only the moves below, and never lets an approval run longer
  than the hours asked for:

      requested -> approved | denied | cancelled | expired
      approved  -> revoked | expired

- `support_access_events`: every step and every action taken under a grant. Only added to.

Like the other staff tables these keep row-level security (decision D20): staff see every
row; an organization's people see their own organization's rows.

Revision ID: cp_0012
Revises: cp_0011
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

revision: str = "cp_0012"
down_revision: str | None = "cp_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STAFF = "current_setting('app.principal_kind', true) = 'staff'"
_MEMBER = (
    "tenant_id::text = ANY (string_to_array(COALESCE(current_setting('app.tenant_ids', true),"
    " ''), ','))"
)
_CLIENT_OWN = (
    "current_setting('app.principal_kind', true) = 'client'"
    " AND current_setting('app.tenant_id', true) <> ''"
    " AND tenant_id::text = current_setting('app.tenant_id', true)"
    f" AND {_MEMBER}"
)

_SQL = f"""
CREATE TABLE public.support_access_preapprovals (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES public.tenants (id) ON DELETE CASCADE,
    max_hours integer NOT NULL CONSTRAINT support_access_preapprovals_hours
        CHECK (max_hours BETWEEN 1 AND 72),
    staff_email text NOT NULL DEFAULT '',
    note text NOT NULL DEFAULT '' CONSTRAINT support_access_preapprovals_note
        CHECK (length(note) <= 500),
    valid_until timestamptz NOT NULL,
    created_by uuid NOT NULL,
    created_email text NOT NULL,
    created_at timestamptz NOT NULL,
    revoked_by uuid,
    revoked_at timestamptz,
    CONSTRAINT support_access_preapprovals_dates CHECK (valid_until > created_at)
);
CREATE INDEX support_access_preapprovals_tenant_idx
    ON public.support_access_preapprovals (tenant_id, valid_until DESC);

CREATE TABLE public.support_access_grants (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES public.tenants (id) ON DELETE CASCADE,
    staff_user_id uuid NOT NULL,
    staff_email text NOT NULL,
    reason text NOT NULL CONSTRAINT support_access_grants_reason
        CHECK (length(reason) BETWEEN 5 AND 500),
    hours integer NOT NULL CONSTRAINT support_access_grants_hours CHECK (hours BETWEEN 1 AND 72),
    state text NOT NULL CONSTRAINT support_access_grants_state
        CHECK (state IN ('requested', 'approved', 'denied', 'cancelled', 'revoked', 'expired')),
    requested_at timestamptz NOT NULL,
    preapproval_id uuid REFERENCES public.support_access_preapprovals (id),
    decided_by uuid,
    decided_email text NOT NULL DEFAULT '',
    decided_at timestamptz,
    decision_note text NOT NULL DEFAULT '',
    starts_at timestamptz,
    expires_at timestamptz,
    ended_at timestamptz,
    ended_by_email text NOT NULL DEFAULT '',
    CONSTRAINT support_access_grants_window CHECK (
        (state IN ('requested', 'denied', 'cancelled'))
        OR (starts_at IS NOT NULL AND expires_at IS NOT NULL AND expires_at > starts_at
            AND expires_at <= starts_at + make_interval(hours => hours))
        OR (state = 'expired' AND starts_at IS NULL)
    )
);
CREATE INDEX support_access_grants_tenant_idx
    ON public.support_access_grants (tenant_id, requested_at DESC);
CREATE INDEX support_access_grants_open_idx
    ON public.support_access_grants (state, expires_at) WHERE state IN ('requested', 'approved');

CREATE TABLE public.support_access_events (
    id uuid PRIMARY KEY,
    grant_id uuid NOT NULL REFERENCES public.support_access_grants (id) ON DELETE CASCADE,
    tenant_id uuid NOT NULL REFERENCES public.tenants (id) ON DELETE CASCADE,
    at timestamptz NOT NULL,
    actor_kind text NOT NULL CONSTRAINT support_access_events_actor
        CHECK (actor_kind IN ('staff', 'client', 'system')),
    actor_email text NOT NULL DEFAULT '',
    action text NOT NULL CONSTRAINT support_access_events_action CHECK (length(action) <= 120),
    detail text NOT NULL DEFAULT '' CONSTRAINT support_access_events_detail
        CHECK (length(detail) <= 500)
);
CREATE INDEX support_access_events_grant_idx ON public.support_access_events (grant_id, at);
CREATE INDEX support_access_events_tenant_idx ON public.support_access_events (tenant_id, at DESC);

CREATE FUNCTION public.support_access_events_kept() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'support access events are only added to';
END;
$$;
CREATE TRIGGER support_access_events_kept
    BEFORE UPDATE ON public.support_access_events
    FOR EACH ROW EXECUTE FUNCTION public.support_access_events_kept();

-- Who asked, for how long and why never change; only the moves in the docstring are allowed;
-- only the organization decides; either side ends early; staff may cancel their own request.
CREATE FUNCTION public.support_access_grant_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    kind text := COALESCE(current_setting('app.principal_kind', true), '');
BEGIN
    IF NEW.tenant_id <> OLD.tenant_id OR NEW.staff_user_id <> OLD.staff_user_id
        OR NEW.staff_email <> OLD.staff_email OR NEW.reason <> OLD.reason
        OR NEW.hours <> OLD.hours OR NEW.requested_at <> OLD.requested_at
        OR NEW.preapproval_id IS DISTINCT FROM OLD.preapproval_id THEN
        RAISE EXCEPTION 'a support access request is not changed once made';
    END IF;
    IF OLD.state = NEW.state THEN
        RAISE EXCEPTION 'a support access grant only moves forward';
    END IF;
    IF NOT (
        (OLD.state = 'requested' AND NEW.state IN ('approved', 'denied', 'cancelled', 'expired'))
        OR (OLD.state = 'approved' AND NEW.state IN ('revoked', 'expired'))
    ) THEN
        RAISE EXCEPTION USING MESSAGE = 'a support access grant cannot move from ' || OLD.state || ' to ' || NEW.state;
    END IF;
    IF NEW.state IN ('approved', 'denied') AND kind <> 'client' THEN
        RAISE EXCEPTION 'only the organization decides on support access';
    END IF;
    IF NEW.state = 'revoked' AND kind NOT IN ('client', 'staff') THEN
        RAISE EXCEPTION 'only the organization or the staff member ends access early';
    END IF;
    IF NEW.state = 'cancelled' AND kind <> 'staff' THEN
        RAISE EXCEPTION 'only staff cancel their own request';
    END IF;
    IF OLD.state = 'approved' AND (NEW.starts_at IS DISTINCT FROM OLD.starts_at
        OR NEW.expires_at IS DISTINCT FROM OLD.expires_at) THEN
        RAISE EXCEPTION 'an approved grant keeps its window';
    END IF;
    IF NEW.state = 'expired' AND OLD.state = 'approved' AND OLD.expires_at > now() THEN
        RAISE EXCEPTION 'a grant expires only when its time is up';
    END IF;
    IF NEW.state = 'approved' AND NEW.expires_at > now() + make_interval(hours => NEW.hours)
        + interval '1 minute' THEN
        RAISE EXCEPTION 'an approval never runs longer than the hours asked for';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER support_access_grant_guard
    BEFORE UPDATE ON public.support_access_grants
    FOR EACH ROW EXECUTE FUNCTION public.support_access_grant_guard();

GRANT SELECT, INSERT, UPDATE ON public.support_access_preapprovals TO connect_app;
GRANT SELECT, INSERT, UPDATE ON public.support_access_grants TO connect_app;
GRANT SELECT, INSERT ON public.support_access_events TO connect_app;

ALTER TABLE public.support_access_preapprovals ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.support_access_preapprovals FORCE ROW LEVEL SECURITY;
CREATE POLICY support_access_preapprovals_select ON public.support_access_preapprovals
    FOR SELECT USING ({_STAFF} OR {_MEMBER});
CREATE POLICY support_access_preapprovals_insert ON public.support_access_preapprovals
    FOR INSERT WITH CHECK ({_CLIENT_OWN});
CREATE POLICY support_access_preapprovals_update ON public.support_access_preapprovals
    FOR UPDATE USING ({_CLIENT_OWN}) WITH CHECK ({_CLIENT_OWN});

ALTER TABLE public.support_access_grants ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.support_access_grants FORCE ROW LEVEL SECURITY;
CREATE POLICY support_access_grants_select ON public.support_access_grants
    FOR SELECT USING ({_STAFF} OR {_MEMBER});
-- Staff ask. Straight to approved only under a standing yes of that organization that is
-- still open, covers the hours and, when it names one, this staff address.
CREATE POLICY support_access_grants_insert ON public.support_access_grants
    FOR INSERT WITH CHECK (
        {_STAFF} AND (
            (state = 'requested' AND preapproval_id IS NULL)
            OR (state = 'approved' AND preapproval_id IS NOT NULL AND EXISTS (
                SELECT 1 FROM public.support_access_preapprovals p
                WHERE p.id = preapproval_id AND p.tenant_id = support_access_grants.tenant_id
                    AND p.revoked_at IS NULL AND p.valid_until > now()
                    AND support_access_grants.hours <= p.max_hours
                    AND (p.staff_email = ''
                         OR lower(p.staff_email) = lower(support_access_grants.staff_email))
                    AND support_access_grants.expires_at
                        <= now() + make_interval(hours => support_access_grants.hours)
                           + interval '1 minute'))
        )
    );
CREATE POLICY support_access_grants_update ON public.support_access_grants
    FOR UPDATE USING ({_STAFF} OR {_CLIENT_OWN}) WITH CHECK ({_STAFF} OR {_CLIENT_OWN});

ALTER TABLE public.support_access_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.support_access_events FORCE ROW LEVEL SECURITY;
CREATE POLICY support_access_events_select ON public.support_access_events
    FOR SELECT USING ({_STAFF} OR {_MEMBER});
CREATE POLICY support_access_events_insert ON public.support_access_events
    FOR INSERT WITH CHECK ({_STAFF} OR {_CLIENT_OWN});
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
