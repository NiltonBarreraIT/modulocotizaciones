CREATE TABLE IF NOT EXISTS integration_quote_attachments(
    id BIGSERIAL PRIMARY KEY,
    quote_id BIGINT NOT NULL REFERENCES quotes(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    attachment_id BIGINT NOT NULL REFERENCES quote_attachments(id) ON DELETE CASCADE,
    received_at TEXT NOT NULL,
    UNIQUE(quote_id,source_id)
);

CREATE INDEX IF NOT EXISTS ix_integration_quote_attachments_quote
ON integration_quote_attachments(quote_id,id);
