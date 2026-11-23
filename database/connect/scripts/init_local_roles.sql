-- Local PostgreSQL only. Docker Compose runs this on a new data volume.
-- The password is for the local application role and is not a production secret.

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'connect_app') THEN
    CREATE ROLE connect_app LOGIN PASSWORD 'connect_app'
      NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
  END IF;
END
$$;
