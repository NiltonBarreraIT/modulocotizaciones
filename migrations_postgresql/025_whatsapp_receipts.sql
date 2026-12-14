CREATE TABLE whatsapp_receipts (
    message_hash TEXT PRIMARY KEY,
    received_at TEXT NOT NULL
);
CREATE INDEX whatsapp_receipts_time ON whatsapp_receipts(received_at);
