CREATE INDEX IF NOT EXISTS ix_quotes_approved_by
ON quotes(approved_by);

CREATE INDEX IF NOT EXISTS ix_audit_quote
ON audit(quote_id);

CREATE INDEX IF NOT EXISTS ix_audit_user
ON audit(user_id);

CREATE INDEX IF NOT EXISTS ix_quote_versions_user
ON quote_versions(user_id);

CREATE INDEX IF NOT EXISTS ix_quote_comments_user
ON quote_comments(user_id);

CREATE INDEX IF NOT EXISTS ix_quote_attachments_user
ON quote_attachments(user_id);

CREATE INDEX IF NOT EXISTS ix_quote_deliveries_delivered_by
ON quote_deliveries(delivered_by);
