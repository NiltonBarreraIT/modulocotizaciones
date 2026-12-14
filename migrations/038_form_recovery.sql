CREATE TABLE form_recovery (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    slot TEXT NOT NULL,
    base_version INTEGER NOT NULL,
    revision TEXT NOT NULL,
    payload TEXT NOT NULL,
    saved_at TEXT NOT NULL,
    PRIMARY KEY (user_id, slot)
);

ALTER TABLE quotes ADD COLUMN submission_key TEXT;
CREATE UNIQUE INDEX uq_quote_submission ON quotes(owner_id, submission_key);
