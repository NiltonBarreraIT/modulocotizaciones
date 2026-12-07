ALTER TABLE catalog_entries RENAME TO catalog_entries_legacy;

CREATE TABLE catalog_entries(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK(kind IN ('area','fabrica','tipo_cotizacion')),
    value TEXT NOT NULL COLLATE NOCASE,
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(kind, value)
);

INSERT INTO catalog_entries(id,kind,value,active,created_at,updated_at)
SELECT id,kind,value,active,created_at,updated_at FROM catalog_entries_legacy;

DROP TABLE catalog_entries_legacy;

CREATE INDEX IF NOT EXISTS ix_catalog_entries_kind_active
ON catalog_entries(kind, active, value);

INSERT OR IGNORE INTO catalog_entries(kind,value,active,created_at,updated_at)
VALUES
('tipo_cotizacion','Referencial',1,datetime('now'),datetime('now')),
('tipo_cotizacion','Comercial',1,datetime('now'),datetime('now')),
('tipo_cotizacion','Técnica-Comercial',1,datetime('now'),datetime('now')),
('tipo_cotizacion','Técnica',1,datetime('now'),datetime('now'));
