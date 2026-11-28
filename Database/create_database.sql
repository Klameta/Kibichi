
    
  
-- Simplify the existing 112 emergency dispatch database.
-- Keeps the 10 core tables:
-- citizens, operators, cases, signals, evidence, locations,
-- transcripts, scores, operator_decisions, audit_events.
--
-- IMPORTANT:
-- 1. Back up the database before running this migration.
-- 2. This removes cell_sectors, outbox_events, and document_embeddings.
-- 3. It also removes locations.cell_sector_id because cell_sectors is removed.
-- 4. Do not run this if you need those advanced features or their stored data.

\set ON_ERROR_STOP on
\connect hackathon_db

BEGIN;

-- Remove the optional cell-tower lookup feature.
ALTER TABLE IF EXISTS locations
    DROP CONSTRAINT IF EXISTS fk_locations_cell_sector;

ALTER TABLE IF EXISTS locations
    DROP COLUMN IF EXISTS cell_sector_id;

DROP TABLE IF EXISTS cell_sectors;

-- Remove optional infrastructure/features for the simpler hackathon version.
DROP TABLE IF EXISTS outbox_events;
DROP TABLE IF EXISTS document_embeddings;

COMMIT;

-- Verify the remaining public tables.
SELECT table_name
FROM information_schema.tables
WHERE table_schema = 'public'
  AND table_type = 'BASE TABLE'
ORDER BY table_name;

