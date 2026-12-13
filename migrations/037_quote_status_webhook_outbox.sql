CREATE TABLE IF NOT EXISTS quote_status_webhook_outbox(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    quote_id INTEGER NOT NULL,
    remote_version INTEGER NOT NULL,
    payload TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT NOT NULL,
    delivered_at TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(quote_id,remote_version),
    FOREIGN KEY(quote_id) REFERENCES quotes(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_quote_status_webhook_pending
ON quote_status_webhook_outbox(delivered_at,next_attempt_at);
