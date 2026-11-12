-- Synthetic local data. Load with the migration role after `alembic upgrade head`.
-- Do not load this file in stage or production.

INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at, updated_at)
VALUES (
  '11111111-1111-4111-8111-111111111111',
  'Example Medical Supply',
  'example-medical-supply',
  true,
  TIMESTAMPTZ '2026-11-12T00:00:00Z',
  TIMESTAMPTZ '2026-11-12T00:00:00Z'
)
ON CONFLICT (slug) DO NOTHING;

INSERT INTO tenant_memberships (id, tenant_id, user_id, role, created_at)
VALUES (
  '22222222-2222-4222-8222-222222222222',
  '11111111-1111-4111-8111-111111111111',
  '33333333-3333-4333-8333-333333333333',
  'owner',
  TIMESTAMPTZ '2026-11-12T00:00:00Z'
)
ON CONFLICT ON CONSTRAINT tenant_memberships_user_unique DO NOTHING;
