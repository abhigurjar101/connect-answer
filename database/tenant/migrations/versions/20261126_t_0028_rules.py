"""Rule sets move to the new `rules` module (wave 2, step 2).

`intake_rule_sets` becomes `rules_rule_sets`. Each row gains `owner` (every row today is
Intake's: "intake"), `kind` (Intake's `source` "medicare" is the kind
`qualification_base`, "client" is `qualification_client`), `scope` (the HCPCS code as
`item_code` and, when the set is for one payer, `payer_id`) with one text of it,
`scope_key`, for the keys. `requirements` is `body`, an object holding the requirements,
each with its kind, key, label and days. New: the state (draft, approved, retired), the
date it applies from, who proposed, approved and retired it and when, a note, `source` and
`legacy_id`.

Intake used the newest version of each product and payer at once, so the newest version of
each is approved, applying from the day it was saved; every older one is retired (kept,
never used again). No person was recorded as approving them: `approved_by` stays empty for
those rows only. `source` is "person" for the client's rules, which a person saved on
Intake's Rules screen, and "intake" for the base rules.

`rules_rule_set_history` is new: every change to a rule set. Each moved row gets one line.

The database refuses two versions with one number for one owner, kind and scope, and two
approved versions of one scope that apply from the same day. The table is renamed, not
copied: only development data exists. `intake_opportunity_rules` stays in Intake: a
diagnosis prefix and a suggestion, not a versioned rule set.

Revision ID: t_0028
Revises: t_0027
Create Date: 2026-11-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0028"
down_revision: str | None = "t_0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.intake_rule_sets RENAME TO rules_rule_sets;
ALTER TABLE public.rules_rule_sets RENAME CONSTRAINT intake_rule_sets_pkey TO rules_rule_sets_pkey;
ALTER TABLE public.rules_rule_sets
    DROP CONSTRAINT intake_rule_sets_version_unique,
    DROP CONSTRAINT intake_rule_sets_source;
ALTER TABLE public.rules_rule_sets RENAME COLUMN requirements TO body;
ALTER TABLE public.rules_rule_sets
    ADD COLUMN owner text NOT NULL DEFAULT 'intake',
    ADD COLUMN kind text NOT NULL DEFAULT '',
    ADD COLUMN scope jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN scope_key text NOT NULL DEFAULT '',
    ADD COLUMN state text NOT NULL DEFAULT 'approved',
    ADD COLUMN effective_from date,
    ADD COLUMN origin text NOT NULL DEFAULT 'person',
    ADD COLUMN proposed_by text NOT NULL DEFAULT '',
    ADD COLUMN updated_at timestamptz,
    ADD COLUMN created_by uuid,
    ADD COLUMN updated_by uuid,
    ADD COLUMN approved_at timestamptz,
    ADD COLUMN approved_by uuid,
    ADD COLUMN retired_at timestamptz,
    ADD COLUMN retired_by uuid,
    ADD COLUMN retire_reason text NOT NULL DEFAULT '',
    ADD COLUMN note text NOT NULL DEFAULT '',
    ADD COLUMN legacy_id text;
UPDATE public.rules_rule_sets SET
    kind = CASE WHEN source = 'medicare' THEN 'qualification_base'
        ELSE 'qualification_client' END,
    scope = CASE WHEN payer_id = '' THEN jsonb_build_object('item_code', hcpcs)
        ELSE jsonb_build_object('item_code', hcpcs, 'payer_id', payer_id) END,
    scope_key = 'item_code=' || hcpcs
        || CASE WHEN payer_id = '' THEN '' ELSE '|payer_id=' || payer_id END,
    body = jsonb_build_object('requirements', coalesce((
        SELECT jsonb_agg(jsonb_build_object(
            'kind', r.value ->> 0,
            'key', r.value ->> 1,
            'label', r.value ->> 2,
            'days', coalesce((r.value ->> 3)::integer, 0)) ORDER BY r.ordinality)
        FROM jsonb_array_elements(body) WITH ORDINALITY AS r (value, ordinality)
    ), '[]'::jsonb)),
    source = CASE WHEN source = 'medicare' THEN 'intake' ELSE 'person' END,
    updated_at = created_at,
    effective_from = (created_at AT TIME ZONE 'UTC')::date,
    approved_at = created_at;
UPDATE public.rules_rule_sets AS r SET
    state = 'retired',
    retired_at = r.created_at,
    retire_reason = 'replaced by version ' || newest.version
    FROM (
        SELECT tenant_id, kind, scope_key, max(version) AS version
        FROM public.rules_rule_sets GROUP BY tenant_id, kind, scope_key
    ) AS newest
    WHERE newest.tenant_id = r.tenant_id AND newest.kind = r.kind
        AND newest.scope_key = r.scope_key AND r.version < newest.version;
ALTER TABLE public.rules_rule_sets DROP COLUMN hcpcs, DROP COLUMN payer_id;
ALTER TABLE public.rules_rule_sets
    ALTER COLUMN owner DROP DEFAULT,
    ALTER COLUMN kind DROP DEFAULT,
    ALTER COLUMN scope DROP DEFAULT,
    ALTER COLUMN scope_key DROP DEFAULT,
    ALTER COLUMN state DROP DEFAULT,
    ALTER COLUMN origin DROP DEFAULT,
    ALTER COLUMN created_at DROP DEFAULT,
    ALTER COLUMN updated_at SET NOT NULL;
ALTER TABLE public.rules_rule_sets
    ADD CONSTRAINT rules_rule_sets_source CHECK (source IN ('person', 'intake', 'legacy')),
    ADD CONSTRAINT rules_rule_sets_state CHECK (state IN ('draft', 'approved', 'retired')),
    ADD CONSTRAINT rules_rule_sets_origin CHECK (origin IN ('person', 'employee')),
    ADD CONSTRAINT rules_rule_sets_proposed
        CHECK ((origin = 'employee') = (proposed_by <> '')),
    ADD CONSTRAINT rules_rule_sets_approved
        CHECK (state <> 'approved' OR (approved_at IS NOT NULL AND effective_from IS NOT NULL)),
    ADD CONSTRAINT rules_rule_sets_retired CHECK ((state = 'retired') = (retired_at IS NOT NULL)),
    ADD CONSTRAINT rules_rule_sets_version CHECK (version >= 1),
    ADD CONSTRAINT rules_rule_sets_version_unique
        UNIQUE (tenant_id, owner, kind, scope_key, version);
CREATE UNIQUE INDEX rules_rule_sets_current_idx
    ON public.rules_rule_sets (tenant_id, owner, kind, scope_key, effective_from)
    WHERE state = 'approved';
CREATE INDEX rules_rule_sets_kind_idx
    ON public.rules_rule_sets (tenant_id, owner, kind, state);
CREATE INDEX rules_rule_sets_changed_idx
    ON public.rules_rule_sets (tenant_id, updated_at DESC);

CREATE TABLE public.rules_rule_set_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    rule_set_id uuid NOT NULL REFERENCES public.rules_rule_sets (id),
    at timestamptz NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    action text NOT NULL CONSTRAINT rules_rule_set_history_action CHECK (action IN
        ('created', 'proposed', 'changed', 'approved', 'retired', 'superseded', 'moved')),
    state text NOT NULL
        CONSTRAINT rules_rule_set_history_state CHECK (state IN ('draft', 'approved', 'retired')),
    by_user uuid,
    by_employee text NOT NULL DEFAULT '',
    note text NOT NULL DEFAULT ''
);
CREATE INDEX rules_rule_set_history_set_idx
    ON public.rules_rule_set_history (tenant_id, rule_set_id, at, seq);
INSERT INTO public.rules_rule_set_history (id, tenant_id, rule_set_id, at, action, state, note)
    SELECT gen_random_uuid(), tenant_id, id, created_at, 'moved', state,
        'moved from Intake''s rule sets'
    FROM public.rules_rule_sets;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
