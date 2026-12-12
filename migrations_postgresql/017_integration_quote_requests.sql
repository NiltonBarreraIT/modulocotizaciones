CREATE TABLE IF NOT EXISTS integration_quote_requests(
    source TEXT NOT NULL CHECK(length(source) BETWEEN 1 AND 50),
    idempotency_key TEXT NOT NULL CHECK(length(idempotency_key) BETWEEN 1 AND 200),
    request_hash TEXT NOT NULL CHECK(length(request_hash) = 64),
    quote_id BIGINT NOT NULL REFERENCES quotes(id) ON DELETE RESTRICT,
    correlation_id TEXT NOT NULL CHECK(length(correlation_id) BETWEEN 1 AND 200),
    received_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY(source,idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_integration_quote_requests_quote
ON integration_quote_requests(quote_id);

CREATE INDEX IF NOT EXISTS ix_integration_quote_requests_correlation
ON integration_quote_requests(correlation_id);
