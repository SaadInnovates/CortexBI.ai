-- Runs once, on first initialisation of the Postgres volume.
-- The superuser (POSTGRES_USER) owns the schema and runs migrations. The API and
-- workers connect as cortexbi_app, which is NOT a superuser and cannot bypass
-- row-level security, so tenant isolation is enforced by the database itself.
CREATE ROLE cortexbi_app LOGIN PASSWORD 'cortexbi_app' NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;

CREATE DATABASE cortexbi_test OWNER cortexbi;

GRANT CONNECT ON DATABASE cortexbi, cortexbi_test TO cortexbi_app;
