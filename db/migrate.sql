SELECT pg_advisory_xact_lock(402701);

CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

SELECT NOT EXISTS (SELECT 1 FROM schema_migrations WHERE version = 1) AS pending \gset
\if :pending
    \ir init.sql
    INSERT INTO schema_migrations (version) VALUES (1);
\endif

SELECT NOT EXISTS (SELECT 1 FROM schema_migrations WHERE version = 2) AS pending \gset
\if :pending
    \ir 002_api.sql
    INSERT INTO schema_migrations (version) VALUES (2);
\endif

SELECT NOT EXISTS (SELECT 1 FROM schema_migrations WHERE version = 3) AS pending \gset
\if :pending
    \ir 003_stream.sql
    INSERT INTO schema_migrations (version) VALUES (3);
\endif

SELECT NOT EXISTS (SELECT 1 FROM schema_migrations WHERE version = 4) AS pending \gset
\if :pending
    \ir 004_integration_1c.sql
    INSERT INTO schema_migrations (version) VALUES (4);
\endif
