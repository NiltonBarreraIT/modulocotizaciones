ALTER TABLE users ADD COLUMN alert_days INTEGER NOT NULL DEFAULT 7
    CHECK(alert_days IN (0,1,3,7,14));
ALTER TABLE users ADD COLUMN followup_days INTEGER NOT NULL DEFAULT 7
    CHECK(followup_days IN (0,3,7,14,30));
