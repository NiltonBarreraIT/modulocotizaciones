ALTER TABLE whatsapp_links ADD COLUMN notify_advances INTEGER NOT NULL DEFAULT 0
CHECK(notify_advances IN (0,1));
