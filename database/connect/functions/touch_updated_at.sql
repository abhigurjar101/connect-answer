-- Updates updated_at on row changes. Migrations execute this file.

CREATE SCHEMA IF NOT EXISTS connect;

CREATE OR REPLACE FUNCTION connect.touch_updated_at()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  NEW.updated_at = now();
  RETURN NEW;
END;
$$;
