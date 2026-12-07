UPDATE quotes
SET data = json_set(
    data,
    '$.estado',
    CASE json_extract(data, '$.estado')
        WHEN 'Elaborando cotización' THEN 'Activa'
        WHEN 'Abierta' THEN 'Activa'
        WHEN 'Enviada' THEN 'Activa'
        WHEN 'Postergada' THEN 'Activa'
        WHEN 'Adjudicada' THEN 'Ganada'
        WHEN 'Anulada' THEN 'Anulada'
        ELSE json_extract(data, '$.estado')
    END
)
WHERE json_extract(data, '$.estado') IN (
    'Elaborando cotización',
    'Abierta',
    'Enviada',
    'Postergada',
    'Adjudicada',
    'Anulada'
);
