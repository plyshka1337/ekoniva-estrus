CREATE TABLE IF NOT EXISTS cows (
    cow_id TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS readings (
    cow_id TEXT NOT NULL REFERENCES cows(cow_id),
    ts TIMESTAMPTZ NOT NULL,
    activity DOUBLE PRECISION,
    rumination DOUBLE PRECISION,
    quality_flag TEXT NOT NULL,

    PRIMARY KEY (cow_id, ts)
);

CREATE TABLE IF NOT EXISTS events (
    event_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cow_id TEXT NOT NULL REFERENCES cows(cow_id),
    event_type TEXT NOT NULL,
    event_ts TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS alerts (
    cow_id TEXT NOT NULL REFERENCES cows(cow_id),
    alert_ts TIMESTAMPTZ NOT NULL,
    estrus_start_est TIMESTAMPTZ,
    window_start TIMESTAMPTZ NOT NULL,
    window_end TIMESTAMPTZ NOT NULL,

    PRIMARY KEY (cow_id, alert_ts),
    CHECK (window_start <= window_end)
);
