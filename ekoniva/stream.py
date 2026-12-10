"""Хранение потока, обработка интервалов и очередь доставки алертов."""

from collections import deque
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import database
from .detector import STEP, Alert, CowState, Measurement
from .evaluate import dt, iso
from .validation import validate_measurement
from .windows import ALERT_FIELDS, rank_windows

RULE_VERSION = 1
HEARTBEAT_TTL = timedelta(seconds=30)
MAX_PACKET_BYTES = 16384
MAX_CLOCK_SKEW = timedelta(minutes=5)


def utc_now():
    return datetime.now(timezone.utc)


def floor_interval(ts):
    utc = ts.astimezone(timezone.utc)
    return utc.replace(hour=utc.hour - utc.hour % 2, minute=0, second=0, microsecond=0)


def initialize(conn, now, grace_seconds):
    if not 0 <= grace_seconds <= 7200:
        raise ValueError("STREAM_GRACE_SECONDS должен быть в диапазоне от 0 до 7200")
    with conn.transaction():
        conn.execute(
            """
            INSERT INTO stream_checkpoint (processed_through, grace_seconds, rule_version)
            VALUES (%s, %s, %s)
            ON CONFLICT (singleton) DO NOTHING
            """,
            (floor_interval(now) - STEP, grace_seconds, RULE_VERSION),
        )
        through, stored_grace, version = conn.execute(
            "SELECT processed_through, grace_seconds, rule_version FROM stream_checkpoint"
        ).fetchone()
        if version != RULE_VERSION:
            raise ValueError("Версия правила отличается от версии контрольной точки")
        if stored_grace != grace_seconds:
            conn.execute("UPDATE stream_checkpoint SET grace_seconds = %s", (grace_seconds,))
        return through


def register_cows(conn, cow_ids):
    cows = sorted(set(cow_ids))
    if any(not cow or cow != cow.strip() or len(cow) > 128 or not cow.isprintable()
           for cow in cows):
        raise ValueError("Идентификатор коровы должен быть печатной строкой до 128 символов")
    with conn.transaction(), conn.cursor() as cursor:
        keys = [(cow,) for cow in cows]
        cursor.executemany("INSERT INTO cows (cow_id) VALUES (%s) ON CONFLICT DO NOTHING", keys)
        cursor.executemany(
            "INSERT INTO stream_cows (cow_id) VALUES (%s) ON CONFLICT DO NOTHING", keys,
        )


def record_rejection(conn, raw, received_at, reason):
    with conn.transaction():
        conn.execute(
            """
            INSERT INTO stream_rejections
                (payload_sha256, reason, first_seen_at, last_seen_at)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (payload_sha256, reason) DO UPDATE
            SET deliveries = stream_rejections.deliveries + 1,
                last_seen_at = GREATEST(stream_rejections.last_seen_at, EXCLUDED.last_seen_at)
            """,
            (sha256(raw).digest(), reason, received_at, received_at),
        )
    return "rejected"


def ingest(conn, raw, received_at, *, qos=1, retained=False):
    if qos != 1 or retained:
        return record_rejection(conn, raw, received_at, "transport")
    if len(raw) > MAX_PACKET_BYTES:
        return record_rejection(conn, raw, received_at, "size")
    try:
        packet = validate_measurement(raw)
    except (ValueError, RecursionError, OverflowError):
        return record_rejection(conn, raw, received_at, "invalid_payload")
    if not packet.cow_id.isprintable() or not packet.quality_flag.isprintable():
        return record_rejection(conn, raw, received_at, "invalid_payload")
    if len(packet.cow_id) > 128 or len(packet.quality_flag) > 128:
        return record_rejection(conn, raw, received_at, "invalid_payload")
    if floor_interval(packet.ts) != packet.ts or packet.ts > received_at + MAX_CLOCK_SKEW:
        return record_rejection(conn, raw, received_at, "timestamp")

    try:
        with conn.transaction():
            if not conn.execute("SELECT 1 FROM stream_cows WHERE cow_id = %s", (packet.cow_id,)).fetchone():
                return record_rejection(conn, raw, received_at, "unknown_cow")
            through, grace = conn.execute(
                "SELECT processed_through, grace_seconds FROM stream_checkpoint FOR UPDATE"
            ).fetchone()
            late = packet.ts <= through or received_at > packet.ts + timedelta(seconds=grace)
            database.save_reading(conn, packet)
            inserted = conn.execute(
                """
                INSERT INTO stream_measurements (cow_id, ts, received_at, late)
                VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING
                """,
                (packet.cow_id, packet.ts, received_at, late),
            ).rowcount
    except ValueError:
        return record_rejection(conn, raw, received_at, "conflict")
    return ("late" if late else "accepted") if inserted else "duplicate"


def close_interval(conn, now):
    """Фиксирует один готовый интервал вместе с состоянием коров и алертами."""
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cursor:
        through, grace = conn.execute(
            "SELECT processed_through, grace_seconds FROM stream_checkpoint FOR UPDATE"
        ).fetchone()
        ts = through + STEP
        if ts + timedelta(seconds=grace) > now:
            return False
        rows = cursor.execute(
            """
            SELECT s.*, r.ts AS reading_ts, r.activity, r.rumination, r.quality_flag
            FROM stream_cows AS s
            LEFT JOIN stream_measurements AS m
                ON m.cow_id = s.cow_id AND m.ts = %s AND NOT m.late
            LEFT JOIN readings AS r ON (r.cow_id, r.ts) = (m.cow_id, m.ts)
            ORDER BY s.cow_id
            """,
            (ts,),
        ).fetchall()
        updates = [process_cow(conn, row, ts) for row in rows]
        cursor.executemany(
            """
            UPDATE stream_cows
            SET history = %s, last_valid_ts = %s, episode_active = %s, recovery = %s,
                last_alert_ts = %s, status = %s, status_ts = %s,
                baseline_activity = %s, baseline_rumination = %s
            WHERE cow_id = %s
            """,
            updates,
        )
        conn.execute("UPDATE stream_checkpoint SET processed_through = %s", (ts,))
        return True


def process_cow(conn, row, ts):
    cow_id = row["cow_id"]
    state = CowState(
        history=deque(Measurement(cow_id, dt(at), activity, rumination, "ok")
                      for at, activity, rumination in row["history"]),
        last_valid=row["last_valid_ts"],
        active=row["episode_active"],
        recovery=row["recovery"],
    )
    if row["reading_ts"] is not None:
        state.packets[ts] = Measurement(cow_id, ts, row["activity"], row["rumination"], row["quality_flag"])
    observation = state.observe(cow_id, ts, warming_up=False)
    last_alert = row["last_alert_ts"]
    if observation.alert is not None:
        database.save_alert(conn, observation.alert)
        last_alert = observation.alert.alert_ts
        conn.execute(
            "INSERT INTO stream_outbox (cow_id, alert_ts) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (cow_id, last_alert),
        )
    history = [[iso(packet.ts), packet.activity, packet.rumination] for packet in state.history]
    return (
        Jsonb(history), state.last_valid, state.active, state.recovery, last_alert,
        observation.status, ts, observation.baseline_activity, observation.baseline_rumination, cow_id,
    )


def next_alert(conn):
    row = conn.execute(
        """
        SELECT a.cow_id, a.alert_ts, a.estrus_start_est, a.window_start, a.window_end
        FROM stream_outbox AS o
        JOIN alerts AS a USING (cow_id, alert_ts)
        WHERE o.published_at IS NULL AND o.next_attempt_at <= NOW()
        ORDER BY o.next_attempt_at, o.alert_ts, o.cow_id
        LIMIT 1
        """
    ).fetchone()
    if row is None:
        return None
    return {
        field: iso(value) if isinstance(value, datetime) else value
        for field, value in zip(ALERT_FIELDS, row)
    }


def record_delivery(conn, alert, published):
    key = alert["cow_id"], dt(alert["alert_ts"])
    if published:
        conn.execute(
            "UPDATE stream_outbox SET published_at = NOW() WHERE cow_id = %s AND alert_ts = %s",
            key,
        )
    else:
        conn.execute(
            """
            UPDATE stream_outbox
            SET attempts = attempts + 1,
                next_attempt_at = NOW() + LEAST(60, 2 ^ LEAST(attempts + 1, 6)) * INTERVAL '1 sec'
            WHERE cow_id = %s AND alert_ts = %s
            """,
            key,
        )


def heartbeat(conn, connected):
    conn.execute(
        "UPDATE stream_checkpoint SET heartbeat_at = NOW(), mqtt_connected = %s",
        (connected,),
    )


def health(conn, now):
    row = conn.execute(
        """
        SELECT processed_through, grace_seconds, heartbeat_at, mqtt_connected,
               (SELECT COUNT(*) FROM stream_cows)
        FROM stream_checkpoint
        """
    ).fetchone()
    if row is None:
        return {"ready": False}
    through, grace, seen, connected, cow_count = row
    target = floor_interval(now - timedelta(seconds=grace))
    return {
        "ready": bool(seen and now - seen <= HEARTBEAT_TTL and connected and through >= target),
        "processed_through": through,
        "heartbeat_at": seen,
        "mqtt_connected": connected,
        "registered_cows": cow_count,
    }


def cow_statuses(conn, cow_id=None):
    """Возвращает только последнее состояние и последний алерт каждой коровы."""
    with conn.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(
            """
            SELECT s.cow_id, s.status, s.status_ts, s.last_valid_ts,
                   s.baseline_activity, s.baseline_rumination,
                   a.alert_ts, a.estrus_start_est, a.window_start, a.window_end,
                   c.confirmed_by, c.confirmed_at
            FROM stream_cows AS s
            LEFT JOIN alerts AS a ON (s.cow_id, s.last_alert_ts) = (a.cow_id, a.alert_ts)
            LEFT JOIN alert_confirmations AS c ON (a.cow_id, a.alert_ts) = (c.cow_id, c.alert_ts)
            WHERE (%s::text IS NULL OR s.cow_id = %s)
            ORDER BY s.cow_id
            """,
            (cow_id, cow_id),
        ).fetchall()


def queue_rows(rows, now):
    cows = {row["cow_id"]: row for row in rows}
    alerts = [
        {field: iso(row[field]) if isinstance(row[field], datetime) else row[field]
         for field in ALERT_FIELDS}
        for row in rows if row["alert_ts"] is not None
    ]
    queue = []
    for window in rank_windows(cows, alerts, now):
        cow = cows[window["cow_id"]]
        source = None
        if cow["alert_ts"] is not None:
            source = Alert(cow["cow_id"], cow["alert_ts"], cow["estrus_start_est"]).window_source
        queue.append({
            **cow, "rank": window["rank"], "window_status": window["window_status"], "window_source": source,
        })
    return queue
