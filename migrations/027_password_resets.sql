ALTER TABLE users ADD COLUMN auth_version INTEGER NOT NULL DEFAULT 0;

CREATE TABLE password_reset_tokens(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash TEXT UNIQUE NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT
);

CREATE INDEX ix_password_reset_tokens_user
ON password_reset_tokens(user_id,expires_at);

CREATE TABLE password_reset_requests(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_key TEXT NOT NULL,
    requested_at TEXT NOT NULL
);

CREATE INDEX ix_password_reset_requests_key
ON password_reset_requests(request_key,requested_at);
