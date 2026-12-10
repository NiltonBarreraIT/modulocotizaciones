CREATE TABLE quote_alert_reads (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    audit_id INTEGER NOT NULL REFERENCES audit(id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, audit_id)
);
