CREATE TABLE IF NOT EXISTS integration_quote_requests(
    source TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    quote_id INTEGER NOT NULL,
    correlation_id TEXT NOT NULL,
    received_at TEXT NOT NULL,
    PRIMARY KEY(source,idempotency_key),
    FOREIGN KEY(quote_id) REFERENCES quotes(id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS ix_integration_quote_requests_quote
ON integration_quote_requests(quote_id);

CREATE INDEX IF NOT EXISTS ix_integration_quote_requests_correlation
ON integration_quote_requests(correlation_id);
