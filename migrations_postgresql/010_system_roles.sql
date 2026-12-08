CREATE TABLE system_roles (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    profile TEXT NOT NULL CHECK(profile IN ('usuario','cotizador','admin'))
);

INSERT INTO system_roles(code,name,description,profile) VALUES
    ('vendedor','Vendedor','Ingresa solicitudes y consulta su cartera.','usuario'),
    ('cotizador','Cotizador','Prepara ofertas y solicita aprobación.','cotizador'),
    ('gerente_comercial','Gerente comercial','Gestiona el flujo comercial y las aprobaciones.','admin'),
    ('superadmin','Superadministrador','Administra el sistema y el flujo comercial.','admin');

ALTER TABLE users ADD COLUMN access_role TEXT REFERENCES system_roles(code);

UPDATE users SET access_role = CASE
    WHEN id = (
        SELECT id FROM users
        WHERE lower(username)='nilton.barrera@i-tsolutions.cl'
           OR lower(email)='nilton.barrera@i-tsolutions.cl'
        ORDER BY CASE WHEN lower(email)='nilton.barrera@i-tsolutions.cl' THEN 0 ELSE 1 END,id
        LIMIT 1
    ) THEN 'superadmin'
    WHEN role='admin' AND EXISTS (
        SELECT 1 FROM users
        WHERE lower(username)='nilton.barrera@i-tsolutions.cl'
           OR lower(email)='nilton.barrera@i-tsolutions.cl'
    ) THEN 'gerente_comercial'
    WHEN role='admin' THEN 'superadmin'
    WHEN EXISTS (SELECT 1 FROM quote_estimators WHERE user_id=users.id) THEN 'cotizador'
    ELSE 'vendedor'
END;

UPDATE users SET role='admin' WHERE access_role='superadmin';
DELETE FROM quote_estimators
WHERE user_id IN (SELECT id FROM users WHERE access_role='superadmin');

CREATE VIEW effective_user_roles AS
SELECT users.id AS user_id, system_roles.code, system_roles.name, system_roles.profile
FROM users
LEFT JOIN quote_estimators ON quote_estimators.user_id=users.id
JOIN system_roles ON system_roles.code=COALESCE(users.access_role, CASE
    WHEN users.role='admin' THEN 'superadmin'
    WHEN quote_estimators.user_id IS NOT NULL THEN 'cotizador'
    ELSE 'vendedor'
END);
