CREATE TABLE IF NOT EXISTS integration_quote_attachments(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quote_id INTEGER NOT NULL,
    source_id TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    attachment_id INTEGER NOT NULL,
    received_at TEXT NOT NULL,
    FOREIGN KEY(quote_id) REFERENCES quotes(id) ON DELETE CASCADE,
    FOREIGN KEY(attachment_id) REFERENCES quote_attachments(id) ON DELETE CASCADE,
    UNIQUE(quote_id,source_id)
);

CREATE INDEX IF NOT EXISTS ix_integration_quote_attachments_quote
ON integration_quote_attachments(quote_id,id);
