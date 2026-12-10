CREATE TABLE stream_checkpoint (
    singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
    processed_through TIMESTAMPTZ NOT NULL,
    grace_seconds INTEGER NOT NULL CHECK (grace_seconds BETWEEN 0 AND 7200),
    rule_version INTEGER NOT NULL,
    heartbeat_at TIMESTAMPTZ,
    mqtt_connected BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE stream_cows (
    cow_id TEXT PRIMARY KEY REFERENCES cows(cow_id),
    history JSONB NOT NULL DEFAULT '[]'::jsonb,
    last_valid_ts TIMESTAMPTZ,
    episode_active BOOLEAN NOT NULL DEFAULT FALSE,
    recovery INTEGER NOT NULL DEFAULT 0,
    last_alert_ts TIMESTAMPTZ,
    status TEXT NOT NULL DEFAULT 'no_data',
    status_ts TIMESTAMPTZ,
    baseline_activity DOUBLE PRECISION,
    baseline_rumination DOUBLE PRECISION,
    FOREIGN KEY (cow_id, last_alert_ts) REFERENCES alerts(cow_id, alert_ts)
);

CREATE TABLE stream_measurements (
    cow_id TEXT NOT NULL REFERENCES stream_cows(cow_id),
    ts TIMESTAMPTZ NOT NULL,
    received_at TIMESTAMPTZ NOT NULL,
    late BOOLEAN NOT NULL,
    PRIMARY KEY (cow_id, ts),
    FOREIGN KEY (cow_id, ts) REFERENCES readings(cow_id, ts)
);

CREATE TABLE stream_rejections (
    payload_sha256 BYTEA NOT NULL,
    reason TEXT NOT NULL,
    first_seen_at TIMESTAMPTZ NOT NULL,
    last_seen_at TIMESTAMPTZ NOT NULL,
    deliveries BIGINT NOT NULL DEFAULT 1,
    PRIMARY KEY (payload_sha256, reason)
);

CREATE TABLE stream_outbox (
    cow_id TEXT NOT NULL,
    alert_ts TIMESTAMPTZ NOT NULL,
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    attempts INTEGER NOT NULL DEFAULT 0,
    published_at TIMESTAMPTZ,
    PRIMARY KEY (cow_id, alert_ts),
    FOREIGN KEY (cow_id, alert_ts) REFERENCES alerts(cow_id, alert_ts)
);

CREATE INDEX stream_outbox_pending_idx
    ON stream_outbox (next_attempt_at, alert_ts, cow_id) WHERE published_at IS NULL;
