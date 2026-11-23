-- Row-level security for tenant-owned data.
-- Staff sessions set app.principal_kind to staff.
-- Client sessions set app.tenant_ids to the membership list and app.tenant_id to the active tenant.
-- A client write with an empty app.tenant_id fails the WITH CHECK clause.

ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenants FORCE ROW LEVEL SECURITY;
ALTER TABLE tenant_memberships ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenant_memberships FORCE ROW LEVEL SECURITY;
ALTER TABLE messaging_outbox ENABLE ROW LEVEL SECURITY;
ALTER TABLE messaging_outbox FORCE ROW LEVEL SECURITY;
ALTER TABLE messaging_inbox ENABLE ROW LEVEL SECURITY;
ALTER TABLE messaging_inbox FORCE ROW LEVEL SECURITY;

CREATE POLICY tenants_select ON tenants
FOR SELECT
USING (
  current_setting('app.principal_kind', true) = 'staff'
  OR id::text = ANY (string_to_array(coalesce(current_setting('app.tenant_ids', true), ''), ','))
);

CREATE POLICY tenants_insert ON tenants
FOR INSERT
WITH CHECK (current_setting('app.principal_kind', true) = 'staff');

CREATE POLICY tenants_update ON tenants
FOR UPDATE
USING (current_setting('app.principal_kind', true) = 'staff')
WITH CHECK (current_setting('app.principal_kind', true) = 'staff');

CREATE POLICY tenants_delete ON tenants
FOR DELETE
USING (current_setting('app.principal_kind', true) = 'staff');

CREATE POLICY tenant_memberships_select ON tenant_memberships
FOR SELECT
USING (
  current_setting('app.principal_kind', true) = 'staff'
  OR tenant_id::text = ANY (string_to_array(coalesce(current_setting('app.tenant_ids', true), ''), ','))
);

CREATE POLICY tenant_memberships_modify ON tenant_memberships
FOR ALL
USING (
  current_setting('app.principal_kind', true) = 'staff'
  OR tenant_id::text = current_setting('app.tenant_id', true)
)
WITH CHECK (
  current_setting('app.principal_kind', true) = 'staff'
  OR (
    current_setting('app.tenant_id', true) <> ''
    AND tenant_id::text = current_setting('app.tenant_id', true)
    AND tenant_id::text = ANY (string_to_array(coalesce(current_setting('app.tenant_ids', true), ''), ','))
  )
);

CREATE POLICY messaging_outbox_select ON messaging_outbox
FOR SELECT
USING (
  current_setting('app.principal_kind', true) = 'staff'
  OR tenant_id::text = ANY (string_to_array(coalesce(current_setting('app.tenant_ids', true), ''), ','))
);

CREATE POLICY messaging_outbox_modify ON messaging_outbox
FOR ALL
USING (
  current_setting('app.principal_kind', true) = 'staff'
  OR tenant_id::text = current_setting('app.tenant_id', true)
)
WITH CHECK (
  current_setting('app.principal_kind', true) = 'staff'
  OR (
    current_setting('app.tenant_id', true) <> ''
    AND tenant_id::text = current_setting('app.tenant_id', true)
  )
);

CREATE POLICY messaging_inbox_select ON messaging_inbox
FOR SELECT
USING (
  current_setting('app.principal_kind', true) = 'staff'
  OR tenant_id::text = ANY (string_to_array(coalesce(current_setting('app.tenant_ids', true), ''), ','))
);

CREATE POLICY messaging_inbox_modify ON messaging_inbox
FOR ALL
USING (
  current_setting('app.principal_kind', true) = 'staff'
  OR tenant_id::text = current_setting('app.tenant_id', true)
)
WITH CHECK (
  current_setting('app.principal_kind', true) = 'staff'
  OR (
    current_setting('app.tenant_id', true) <> ''
    AND tenant_id::text = current_setting('app.tenant_id', true)
  )
);
