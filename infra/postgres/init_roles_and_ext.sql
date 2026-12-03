-- One-time admin initialization script (run as postgres_admin ONLY).
-- Usage:
--   psql -h 127.0.0.1 -p 5432 -U postgres_admin -d postgres -v owner_password='...' -v app_password='...' -f init_roles_and_ext.sql

\set ON_ERROR_STOP on

SELECT format('CREATE ROLE sarathi_owner WITH LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS', :'owner_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sarathi_owner')
\gexec

SELECT format('CREATE ROLE sarathi_app WITH LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS', :'app_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sarathi_app')
\gexec

SELECT 'CREATE DATABASE sarathi OWNER sarathi_owner ENCODING ''UTF8'''
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'sarathi')
\gexec

\connect sarathi

CREATE EXTENSION IF NOT EXISTS vector;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO sarathi_owner;
GRANT USAGE ON SCHEMA public TO sarathi_app;

ALTER DEFAULT PRIVILEGES FOR ROLE sarathi_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO sarathi_app;
ALTER DEFAULT PRIVILEGES FOR ROLE sarathi_owner IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO sarathi_app;
