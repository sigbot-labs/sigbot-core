-- Apply only to the independent timescaledb database, as its extension owner.
BEGIN;
SELECT pg_advisory_xact_lock(1936287587);
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_available_extensions WHERE name='timescaledb') THEN
        RAISE EXCEPTION 'This database image does not provide the timescaledb extension';
    END IF;
    IF NOT 'timescaledb'=ANY(string_to_array(replace(current_setting('shared_preload_libraries'),' ',''),',')) THEN
        RAISE EXCEPTION 'TimescaleDB must be preloaded; configure shared_preload_libraries and restart this TimescaleDB instance';
    END IF;
END $$;
CREATE EXTENSION IF NOT EXISTS timescaledb;
COMMIT;
