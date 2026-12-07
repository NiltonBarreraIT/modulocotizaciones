UPDATE quotes
SET data = jsonb_set(
    data::jsonb,
    '{estado}',
    to_jsonb((
        CASE data::jsonb->>'estado'
            WHEN 'Elaborando cotización' THEN 'Activa'
            WHEN 'Abierta' THEN 'Activa'
            WHEN 'Enviada' THEN 'Activa'
            WHEN 'Postergada' THEN 'Activa'
            WHEN 'Adjudicada' THEN 'Ganada'
            WHEN 'Anulada' THEN 'Anulada'
            ELSE data::jsonb->>'estado'
        END
    )::text),
    true
)::text
WHERE data::jsonb->>'estado' IN (
    'Elaborando cotización',
    'Abierta',
    'Enviada',
    'Postergada',
    'Adjudicada',
    'Anulada'
);
