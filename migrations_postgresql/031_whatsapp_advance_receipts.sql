ALTER TABLE whatsapp_advance_outbox ADD COLUMN meta_status TEXT;
ALTER TABLE whatsapp_advance_outbox ADD COLUMN meta_status_at TEXT;
ALTER TABLE whatsapp_advance_outbox ADD COLUMN meta_error_code TEXT;
CREATE INDEX ix_whatsapp_advance_outbox_message_id
ON whatsapp_advance_outbox(message_id);
