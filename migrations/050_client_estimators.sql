CREATE TABLE client_estimators (
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    is_primary INTEGER NOT NULL DEFAULT 0 CHECK(is_primary IN (0,1)),
    PRIMARY KEY(client_id,user_id)
);
CREATE UNIQUE INDEX ux_client_primary_estimator ON client_estimators(client_id)
WHERE is_primary=1;
CREATE INDEX ix_client_estimators_user ON client_estimators(user_id,client_id);
ALTER TABLE quotes ADD COLUMN target_estimator_id INTEGER REFERENCES users(id);
CREATE INDEX ix_quotes_target_estimator ON quotes(target_estimator_id);
