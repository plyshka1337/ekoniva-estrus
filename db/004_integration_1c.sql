CREATE TABLE IF NOT EXISTS onec_exports (
    cow_id TEXT NOT NULL,
    alert_ts TIMESTAMPTZ NOT NULL,
    window_start TIMESTAMPTZ NOT NULL,
    window_end TIMESTAMPTZ NOT NULL,
    semen_code TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 100),
    technician_task_id TEXT UNIQUE,
    semen_order_id TEXT UNIQUE,
    sent_at TIMESTAMPTZ,
    PRIMARY KEY (cow_id, alert_ts),
    FOREIGN KEY (cow_id, alert_ts) REFERENCES alerts(cow_id, alert_ts),
    CHECK (window_start <= window_end),
    CHECK ((technician_task_id IS NULL AND semen_order_id IS NULL AND sent_at IS NULL)
        OR (technician_task_id IS NOT NULL AND semen_order_id IS NOT NULL AND sent_at IS NOT NULL))
);
