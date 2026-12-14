ALTER TABLE whatsapp_links ADD COLUMN pilot INTEGER NOT NULL DEFAULT 0 CHECK(pilot IN (0,1));
CREATE TABLE whatsapp_chat (
    user_id INTEGER PRIMARY KEY REFERENCES whatsapp_links(user_id) ON DELETE CASCADE,
    context TEXT NOT NULL,
    expires BIGINT NOT NULL
);
CREATE TABLE whatsapp_replies (
    message_hash TEXT PRIMARY KEY REFERENCES whatsapp_receipts(message_hash) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES whatsapp_links(user_id) ON DELETE CASCADE,
    ciphertext TEXT NOT NULL,
    expires BIGINT NOT NULL,
    lease BIGINT NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0
);
