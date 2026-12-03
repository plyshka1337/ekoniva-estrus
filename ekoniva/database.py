"""Подключение к PostgreSQL, запись и чтение данных."""

import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from .detector import Measurement, Alert
from .evaluate import iso

def connect():
    """Создаёт подключение к базе данных."""
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")

    return psycopg.connect(
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
        dbname=os.getenv("POSTGRES_DB", "ekoniva"),
        user=os.getenv("POSTGRES_USER", "ekoniva"),
        password=os.getenv("POSTGRES_PASSWORD", "ekoniva_dev"),
        options="-c timezone=UTC",
        connect_timeout=5,
    )

def save_reading(conn, measurement: Measurement):
    """Сохраняет измерение без дублирования данных."""
    conn.execute(
        """
        INSERT INTO cows (cow_id)
        VALUES (%s)
        ON CONFLICT (cow_id) DO NOTHING
        """,
        (measurement.cow_id,),
    )

    result = conn.execute(
        """
        INSERT INTO readings (cow_id, ts, activity, rumination, quality_flag)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (cow_id, ts) DO NOTHING
        """,
        (
            measurement.cow_id,
            measurement.ts,
            measurement.activity,
            measurement.rumination,
            measurement.quality_flag,
        ),
    )

    if result.rowcount == 1:
        return True

    existing = conn.execute(
        """
        SELECT activity, rumination, quality_flag
        FROM readings
        WHERE cow_id = %s AND ts = %s
        """,
        (measurement.cow_id, measurement.ts),
    ).fetchone()

    if existing == (
        measurement.activity,
        measurement.rumination,
        measurement.quality_flag,
    ):
        return False

    raise ValueError(
        f"Конфликт пакетов: {measurement.cow_id} {measurement.ts}"
    )

def get_readings(conn, cow_id):
    """Возвращает историю измерений коровы."""
    rows = conn.execute(
        """
        SELECT cow_id, ts, activity, rumination, quality_flag
        FROM readings
        WHERE cow_id = %s
        ORDER BY ts
        """,
        (cow_id,),
    ).fetchall()

    return [Measurement(*row) for row in rows]

def save_alert(conn, alert: Alert):
    """Сохраняет алерт без дублирования данных."""
    conn.execute(
        """
        INSERT INTO cows (cow_id)
        VALUES (%s)
        ON CONFLICT (cow_id) DO NOTHING
        """,
        (alert.cow_id,),
    )

    result = conn.execute(
        """
        INSERT INTO alerts (
            cow_id, alert_ts, estrus_start_est,
            window_start, window_end
        )
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (cow_id, alert_ts) DO NOTHING
        """,
        (
            alert.cow_id,
            alert.alert_ts,
            alert.estrus_start_est,
            alert.window_start,
            alert.window_end,
        ),
    )

    if result.rowcount == 1:
        return True

    existing = conn.execute(
        """
        SELECT estrus_start_est, window_start, window_end
        FROM alerts
        WHERE cow_id = %s AND alert_ts = %s
        """,
        (alert.cow_id, alert.alert_ts),
    ).fetchone()

    if existing == (
        alert.estrus_start_est,
        alert.window_start,
        alert.window_end,
    ):
        return False

    raise ValueError(
        f"Конфликт алертов: {alert.cow_id} {alert.alert_ts}"
    )

def get_alerts(conn, cow_id):
    """Возвращает сохранённые алерты коровы."""
    rows = conn.execute(
        """
        SELECT cow_id, alert_ts, estrus_start_est,
               window_start, window_end
        FROM alerts
        WHERE cow_id = %s
        ORDER BY alert_ts
        """,
        (cow_id,),
    ).fetchall()

    return [
        {
            "cow_id": row[0],
            "alert_ts": iso(row[1]),
            "estrus_start_est": (
                iso(row[2]) if row[2] is not None else None
            ),
            "window_start": iso(row[3]),
            "window_end": iso(row[4]),
        }
        for row in rows
    ]
