CREATE TABLE whatsapp_drafts (
    token TEXT PRIMARY KEY,
    actor_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    link_id INTEGER REFERENCES whatsapp_links(user_id) ON DELETE CASCADE,
    profile TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0,
    expires BIGINT NOT NULL,
    payload TEXT NOT NULL,
    result TEXT
);
CREATE INDEX whatsapp_draft_expiry ON whatsapp_drafts(expires);
CREATE TABLE whatsapp_opportunities (
    opportunity_id BIGINT PRIMARY KEY,
    seller_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    expires BIGINT NOT NULL
);
CREATE TABLE whatsapp_requests (
    quote_id INTEGER PRIMARY KEY REFERENCES quotes(id) ON DELETE CASCADE,
    opportunity_id BIGINT
);
