"""The AI usage meter: every model call, the model prices staff keep, and each
organization's monthly AI limit.

- `ai_usage_call`: one row per model turn: when, the organization (none for the public
  website), the AI employee and feature, the vendor and model, and the tokens in, cached
  and out. Never a prompt or an answer: no text at all (PHI). Only ever added.
- `ai_model_price`: what a model costs per million tokens from a day on. A new price is a
  new row with a later `effective_from`; a row is never changed. Cost is worked out when a
  report is read, from the price in force on the day of each call. The starter rows below
  are marked `starter`: they are placeholders for staff to check against the vendor's own
  price list, never a quote.
- `ai_usage_limit`: an organization's optional monthly limit in US dollars and what a
  person chose to happen when it is reached: `warn` (the default; nothing stops) or
  `pause_new_work` (new AI work waits; work already started always finishes).

Revision ID: pl_0007
Revises: pl_0006
Create Date: 2026-12-02
"""

from collections.abc import Sequence

from alembic import op

revision: str = "pl_0007"
down_revision: str | None = "pl_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.ai_usage_call (
    id uuid PRIMARY KEY,
    called_at timestamptz NOT NULL,
    tenant_id uuid,
    employee varchar(64) NOT NULL,
    feature varchar(64) NOT NULL,
    provider varchar(32) NOT NULL,
    model varchar(128) NOT NULL,
    input_tokens integer NOT NULL CONSTRAINT ai_usage_call_input CHECK (input_tokens >= 0),
    cached_tokens integer NOT NULL DEFAULT 0
        CONSTRAINT ai_usage_call_cached CHECK (cached_tokens >= 0 AND cached_tokens <= input_tokens),
    output_tokens integer NOT NULL CONSTRAINT ai_usage_call_output CHECK (output_tokens >= 0),
    outcome varchar(16) NOT NULL DEFAULT 'answered'
        CONSTRAINT ai_usage_call_outcome CHECK (outcome IN ('answered', 'refused', 'truncated', 'failed')),
    measured boolean NOT NULL DEFAULT true
);
CREATE INDEX ai_usage_call_tenant_idx ON public.ai_usage_call (tenant_id, called_at);
CREATE INDEX ai_usage_call_time_idx ON public.ai_usage_call (called_at);

CREATE TABLE public.ai_model_price (
    id uuid PRIMARY KEY,
    provider varchar(32) NOT NULL,
    model varchar(128) NOT NULL CONSTRAINT ai_model_price_model CHECK (model <> ''),
    effective_from date NOT NULL,
    input_per_million numeric(14, 6) NOT NULL CONSTRAINT ai_model_price_input CHECK (input_per_million >= 0),
    cached_input_per_million numeric(14, 6) NOT NULL
        CONSTRAINT ai_model_price_cached CHECK (cached_input_per_million >= 0),
    output_per_million numeric(14, 6) NOT NULL CONSTRAINT ai_model_price_output CHECK (output_per_million >= 0),
    currency varchar(3) NOT NULL DEFAULT 'USD',
    starter boolean NOT NULL DEFAULT false,
    note varchar(500) NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    created_by varchar(200) NOT NULL DEFAULT '',
    CONSTRAINT ai_model_price_once UNIQUE (provider, model, effective_from)
);

CREATE FUNCTION public.ai_model_price_kept() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'a model price is never changed or removed; add one with a later date';
END;
$$;
CREATE TRIGGER ai_model_price_kept BEFORE UPDATE OR DELETE ON public.ai_model_price
    FOR EACH ROW EXECUTE FUNCTION public.ai_model_price_kept();

CREATE TABLE public.ai_usage_limit (
    tenant_id uuid PRIMARY KEY,
    monthly_limit numeric(12, 2) CONSTRAINT ai_usage_limit_amount CHECK (monthly_limit > 0),
    at_limit varchar(16) NOT NULL DEFAULT 'warn'
        CONSTRAINT ai_usage_limit_at_limit CHECK (at_limit IN ('warn', 'pause_new_work')),
    changed_at timestamptz NOT NULL DEFAULT now(),
    changed_by varchar(200) NOT NULL DEFAULT ''
);

-- Starter values only: placeholders for staff to check against each vendor's price list.
INSERT INTO public.ai_model_price (id, provider, model, effective_from, input_per_million,
    cached_input_per_million, output_per_million, starter, note, created_by) VALUES
    ('a1000000-0000-4000-8000-000000000001', 'anthropic', 'claude-sonnet', '2026-01-01',
        3.00, 0.30, 15.00, true, 'Starter value: check the vendor price list', 'migration'),
    ('a1000000-0000-4000-8000-000000000002', 'anthropic', 'claude-haiku', '2026-01-01',
        1.00, 0.10, 5.00, true, 'Starter value: check the vendor price list', 'migration'),
    ('a1000000-0000-4000-8000-000000000003', 'anthropic', 'claude-opus', '2026-01-01',
        5.00, 0.50, 25.00, true, 'Starter value: check the vendor price list', 'migration'),
    ('a1000000-0000-4000-8000-000000000004', 'azure', 'gpt-4.1', '2026-01-01',
        2.00, 0.50, 8.00, true, 'Starter value: check the Azure retail price list', 'migration'),
    ('a1000000-0000-4000-8000-000000000005', 'azure', 'gpt-4o', '2026-01-01',
        2.50, 1.25, 10.00, true, 'Starter value: check the Azure retail price list', 'migration'),
    ('a1000000-0000-4000-8000-000000000006', 'azure', 'gpt-5', '2026-01-01',
        1.25, 0.125, 10.00, true, 'Starter value: check the Azure retail price list', 'migration');

GRANT SELECT, INSERT ON public.ai_usage_call, public.ai_model_price TO connect_app;
GRANT SELECT, INSERT, UPDATE ON public.ai_usage_limit TO connect_app;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
