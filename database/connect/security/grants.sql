-- Grants for the restricted application role. Safe to run again after the role exists.
-- The migration executes this file. Production creates connect_app before migrate.

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'connect_app') THEN
    GRANT USAGE ON SCHEMA public TO connect_app;
    GRANT USAGE ON SCHEMA connect TO connect_app;
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE
      tenants, tenant_memberships, messaging_outbox, messaging_inbox TO connect_app;
    GRANT EXECUTE ON FUNCTION connect.touch_updated_at() TO connect_app;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public
      GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO connect_app;
  END IF;
END
$$;
