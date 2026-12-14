CREATE TABLE whatsapp_links (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    mobile TEXT UNIQUE NOT NULL,
    can_read INTEGER NOT NULL CHECK(can_read IN (0,1)),
    can_create INTEGER NOT NULL CHECK(can_create IN (0,1)),
    verified_at TEXT,
    code_hash TEXT,
    expires_at BIGINT NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE whatsapp_events (
    occurred_at TEXT NOT NULL,
    user_id INTEGER,
    actor_id INTEGER,
    action TEXT NOT NULL
);
