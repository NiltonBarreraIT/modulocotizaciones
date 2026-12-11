CREATE TABLE IF NOT EXISTS client_contacts(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER NOT NULL,
    full_name TEXT NOT NULL CHECK(length(trim(full_name)) BETWEEN 1 AND 150),
    position TEXT NOT NULL DEFAULT '' CHECK(length(position) <= 150),
    email TEXT NOT NULL DEFAULT '' CHECK(length(email) <= 254),
    phone TEXT NOT NULL DEFAULT '' CHECK(length(phone) <= 50),
    is_primary INTEGER NOT NULL DEFAULT 0 CHECK(is_primary IN (0,1)),
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(client_id) REFERENCES clients(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_client_contacts_client_active
ON client_contacts(client_id,active,full_name);

CREATE UNIQUE INDEX IF NOT EXISTS ux_client_contacts_client_email
ON client_contacts(client_id,email COLLATE NOCASE)
WHERE email <> '';

ALTER TABLE quotes ADD COLUMN client_contact_id INTEGER REFERENCES client_contacts(id);
CREATE INDEX IF NOT EXISTS ix_quotes_client_contact ON quotes(client_contact_id);
