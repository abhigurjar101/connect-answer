"""A person's own preferences, and the organization's defaults for people who never chose.

In each organization's own database, next to the people they belong to (D30):

- `identity_person_preferences`: one row per person and key. The first key is `ui`, the
  look of the workspace: `new` (the current screens) or `classic` (the earlier product's
  screens, rebuilt). A person with no row follows the organization's default.
- `identity_organization_preferences`: one row per key, set by an owner or administrator.
  With no row the platform's own default applies (`new`).

Values are checked by the application, which knows the keys; the tables only bound their
length. Forward-only.

Revision ID: t_0077
Revises: t_0076
Create Date: 2026-12-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0077"
down_revision: str | None = "t_0076"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.identity_person_preferences (
    user_id uuid NOT NULL REFERENCES public.app_user (id) ON DELETE CASCADE,
    key text NOT NULL
        CONSTRAINT identity_person_preferences_key CHECK (length(key) BETWEEN 1 AND 40),
    value text NOT NULL
        CONSTRAINT identity_person_preferences_value CHECK (length(value) BETWEEN 1 AND 200),
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (user_id, key)
);

CREATE TABLE public.identity_organization_preferences (
    key text PRIMARY KEY
        CONSTRAINT identity_organization_preferences_key CHECK (length(key) BETWEEN 1 AND 40),
    value text NOT NULL
        CONSTRAINT identity_organization_preferences_value CHECK (length(value) BETWEEN 1 AND 200),
    updated_at timestamptz NOT NULL,
    updated_by uuid
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
