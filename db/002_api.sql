CREATE TABLE IF NOT EXISTS alert_confirmations (
    cow_id TEXT NOT NULL,
    alert_ts TIMESTAMPTZ NOT NULL,
    confirmed_by TEXT NOT NULL,
    confirmed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    PRIMARY KEY (cow_id, alert_ts),

    FOREIGN KEY (cow_id, alert_ts)
        REFERENCES alerts(cow_id, alert_ts)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username TEXT NOT NULL,
    role TEXT NOT NULL,
    action TEXT NOT NULL,
    cow_id TEXT,
    alert_ts TIMESTAMPTZ,
    outcome TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);