"""The permission catalog's kill switch and its display details (D49, blueprint 09 §3).

- `auth_feature.is_enabled`: the organization's switch for a whole feature. Off closes
  every functionality under it, for role grants and the person's own grants alike. It
  starts on everywhere, so nobody's access changes; the catalog sync never turns it back on.
- `auth_feature.description`, `sort_order` and `auth_functionality.kind`, `description`,
  `sort_order`: how the role editor and the screens group and order the catalog. `kind` is
  1 screen, 2 tab, 3 action, 4 form, 5 API. Display only: never used to decide access.

Constant defaults, so PostgreSQL adds the columns without rewriting the tables.

Forward-only.

Revision ID: t_0115
Revises: t_0114
Create Date: 2026-12-15
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0115"
down_revision: str | None = "t_0114"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.auth_feature
    ADD COLUMN is_enabled boolean NOT NULL DEFAULT true,
    ADD COLUMN description text NOT NULL DEFAULT '',
    ADD COLUMN sort_order smallint NOT NULL DEFAULT 0;

ALTER TABLE public.auth_functionality
    ADD COLUMN kind smallint NOT NULL DEFAULT 1
        CONSTRAINT auth_functionality_kind CHECK (kind BETWEEN 1 AND 5),
    ADD COLUMN description text NOT NULL DEFAULT '',
    ADD COLUMN sort_order smallint NOT NULL DEFAULT 0;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
