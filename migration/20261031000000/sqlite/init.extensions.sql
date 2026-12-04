-- JSON functions are built in to the linked SQLite; no dynamic extension loading is needed.
-- Foreign keys must also be enabled on every application connection.
PRAGMA foreign_keys=ON;
SELECT json_valid('{}');
