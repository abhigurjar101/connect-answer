-- Local Compose only: runs once, when the postgres volume is first created.
-- Creates the shared databases (ADR-002). Tenant databases (t_{key}) are created by the
-- tenant provisioner, never here. Role layout and grants belong to the backend migrations.

CREATE DATABASE connect_control_plane;
CREATE DATABASE connect_platform;
-- Ory Hydra keeps its own database, never a tenant or platform database (ADR-004 §3).
CREATE DATABASE hydra;

-- pgvector in template1, so every tenant database created later has the extension available.
\connect template1
CREATE EXTENSION IF NOT EXISTS vector;
\connect connect_platform
CREATE EXTENSION IF NOT EXISTS vector;
