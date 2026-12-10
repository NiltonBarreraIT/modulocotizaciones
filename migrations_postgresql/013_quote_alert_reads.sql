CREATE TABLE quote_alert_reads (
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    audit_id BIGINT NOT NULL REFERENCES audit(id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, audit_id)
);
