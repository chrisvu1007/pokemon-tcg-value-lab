\getenv reader READER_PASSWORD
\getenv writer WRITER_PASSWORD
BEGIN;
SELECT 'CREATE ROLE tcg_reader LOGIN'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='tcg_reader') \gexec
SELECT 'CREATE ROLE tcg_collector LOGIN'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='tcg_collector') \gexec
ALTER ROLE tcg_reader PASSWORD :'reader';
ALTER ROLE tcg_collector PASSWORD :'writer';
ALTER ROLE tcg_reader SET default_transaction_read_only = on;
ALTER ROLE tcg_reader SET statement_timeout = '20s';
ALTER ROLE tcg_reader SET idle_in_transaction_session_timeout = '30s';
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO tcg_reader, tcg_collector;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO tcg_reader, tcg_collector;
GRANT INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO tcg_collector;
REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM tcg_collector;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO tcg_collector;
COMMIT;
