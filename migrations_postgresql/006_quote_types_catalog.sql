ALTER TABLE catalog_entries
DROP CONSTRAINT IF EXISTS catalog_entries_kind_check;

ALTER TABLE catalog_entries
ADD CONSTRAINT catalog_entries_kind_check
CHECK(kind IN ('area','fabrica','tipo_cotizacion'));

INSERT INTO catalog_entries(kind,value,active,created_at,updated_at)
VALUES
('tipo_cotizacion','Referencial',1,CURRENT_TIMESTAMP::text,CURRENT_TIMESTAMP::text),
('tipo_cotizacion','Comercial',1,CURRENT_TIMESTAMP::text,CURRENT_TIMESTAMP::text),
('tipo_cotizacion','Técnica-Comercial',1,CURRENT_TIMESTAMP::text,CURRENT_TIMESTAMP::text),
('tipo_cotizacion','Técnica',1,CURRENT_TIMESTAMP::text,CURRENT_TIMESTAMP::text)
ON CONFLICT DO NOTHING;
