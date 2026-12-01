-- Apply only to the independent vector database, as its extension owner.
BEGIN;
SELECT pg_advisory_xact_lock(1936287587);
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_available_extensions WHERE name='vector') THEN
        RAISE EXCEPTION 'This database image does not provide the vector extension';
    END IF;
END $$;
CREATE EXTENSION IF NOT EXISTS vector;
COMMIT;
