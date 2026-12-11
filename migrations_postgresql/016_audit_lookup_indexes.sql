CREATE INDEX IF NOT EXISTS ix_audit_quote_action_id
ON audit(quote_id, action, id);

CREATE INDEX IF NOT EXISTS ix_audit_action_id
ON audit(action, id);
