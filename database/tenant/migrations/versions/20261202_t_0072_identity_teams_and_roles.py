"""People administration: teams with a manager, deactivated accounts, the organization's
sign-in settings, custom roles, and tasks given to a team.

In each organization's own database, next to the people they name (D30):

- `identity_teams`: a team of the organization's people, with an optional manager (one of
  its people). A team is never deleted, only made inactive, so the records that name it keep
  their meaning. Names are unique, ignoring case.
- `identity_team_members`: who is in a team. A person may be in several teams.
- `app_user.deactivated_at`: when an administrator deactivated the account. The account's
  history, role and grants are kept; `status` 'disabled' already refuses sign-in.
- `identity_sign_in_settings`: one row per organization: two-step sign-in required for
  everyone, the session length, and how many wrong passwords lock an account. Empty values
  follow the platform's own settings.
- `role`: a description, the role a custom role was copied from, and when it changed.
  Custom roles are rows with `is_system` false.
- `tenant_invitation.role`: any role of the organization but the owner, so a person can be
  invited with a custom role.
- `workqueue_tasks.assigned_team_id`: a task given to a team; anyone in it may take it.
- `audit_entry`: indexes to read one person's entries for their activity page.

Forward-only.

Revision ID: t_0072
Revises: t_0071
Create Date: 2026-12-02
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0072"
down_revision: str | None = "t_0071"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.identity_teams (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL CONSTRAINT identity_teams_name CHECK (length(name) BETWEEN 1 AND 80),
    description text NOT NULL DEFAULT ''
        CONSTRAINT identity_teams_description CHECK (length(description) <= 500),
    manager_user_id uuid REFERENCES public.app_user (id) ON DELETE SET NULL,
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE UNIQUE INDEX identity_teams_name_unique ON public.identity_teams (tenant_id, lower(name));
CREATE INDEX identity_teams_manager_idx ON public.identity_teams (manager_user_id);

CREATE TABLE public.identity_team_members (
    team_id uuid NOT NULL REFERENCES public.identity_teams (id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES public.app_user (id) ON DELETE CASCADE,
    added_at timestamptz NOT NULL,
    added_by uuid,
    PRIMARY KEY (team_id, user_id)
);
CREATE INDEX identity_team_members_user_idx ON public.identity_team_members (user_id);

ALTER TABLE public.app_user ADD COLUMN deactivated_at timestamptz;

CREATE TABLE public.identity_sign_in_settings (
    tenant_id uuid PRIMARY KEY,
    require_two_step boolean NOT NULL DEFAULT false,
    session_hours smallint
        CONSTRAINT identity_sign_in_settings_session
        CHECK (session_hours IS NULL OR session_hours IN (1, 2, 4, 8, 12, 24)),
    lockout_failures smallint
        CONSTRAINT identity_sign_in_settings_lockout
        CHECK (lockout_failures IS NULL OR lockout_failures BETWEEN 3 AND 10),
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

ALTER TABLE public.role
    ADD COLUMN description text NOT NULL DEFAULT ''
        CONSTRAINT role_description CHECK (length(description) <= 300),
    ADD COLUMN based_on varchar(32),
    ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now();
CREATE UNIQUE INDEX role_name_unique ON public.role (lower(name));

ALTER TABLE public.tenant_invitation DROP CONSTRAINT tenant_invitation_role;
-- No foreign key: an accepted or revoked invitation keeps the role it named after an unused
-- custom role is removed. The application checks the role exists when it invites.
ALTER TABLE public.tenant_invitation
    ADD CONSTRAINT tenant_invitation_role CHECK (role <> 'owner' AND length(role) <= 32);

ALTER TABLE public.workqueue_tasks ADD COLUMN assigned_team_id uuid;
CREATE INDEX workqueue_tasks_team_idx
    ON public.workqueue_tasks (tenant_id, status, assigned_team_id)
    WHERE assigned_team_id IS NOT NULL;

CREATE INDEX audit_entry_target_seq_idx ON public.audit_entry (target_type, target_id, chain_seq);
CREATE INDEX audit_entry_actor_idx ON public.audit_entry (actor_id, chain_seq);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
