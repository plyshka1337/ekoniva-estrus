import json
import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from ekoniva import database, stream
from ekoniva.detector import STEP, Measurement
from ekoniva.evaluate import dt, iso
from ekoniva.mqtt import Connection, wait_for
from ekoniva.simulator import frames, generate
from ekoniva.worker import Broker, BrokerSettings, WORKER_LOCK, deliver_alert, serve

GRACE = 120
ALERT_AT = dt("2026-12-01T10:00:00Z")
EXPECTED_ALERT = {
    "cow_id": "C-001",
    "alert_ts": "2026-12-01T10:00:00Z",
    "estrus_start_est": "2026-12-01T08:00:00Z",
    "window_start": "2026-12-01T12:00:00Z",
    "window_end": "2026-12-01T20:00:00Z",
}


class AcknowledgementTests(unittest.TestCase):
    def setUp(self):
        settings = BrokerSettings("localhost", 1883, "test", "test", "readings", "alerts")
        self.receive = Mock()
        self.broker = Broker(settings, self.receive)
        self.client = Mock()
        self.client.ack.return_value = 0
        self.message = SimpleNamespace(mid=5, qos=1)

    def test_ack_follows_ingest(self):
        calls = Mock()
        calls.attach_mock(self.receive, "receive")
        calls.attach_mock(self.client.ack, "ack")
        self.broker.on_message(self.client, None, self.message)
        self.assertEqual([call[0] for call in calls.mock_calls], ["receive", "ack"])

    def test_failed_ingest_leaves_packet_unacknowledged(self):
        self.receive.side_effect = psycopg.OperationalError("database unavailable")
        self.broker.on_message(self.client, None, self.message)
        self.client.ack.assert_not_called()
        self.client.disconnect.assert_called_once()
        self.assertIsInstance(self.broker.error, psycopg.OperationalError)


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


@unittest.skipUnless(os.getenv("RUN_STREAM_TESTS") == "1", "Requires an isolated live MQTT and PostgreSQL stack")
class WorkerIntegrationTests(unittest.TestCase):
    def setUp(self):
        suffix = uuid4().hex
        self.dbname = f"stream_test_{suffix}"
        self.settings = replace(BrokerSettings.from_env(), client_id=f"stream-test-{suffix}")
        with database.connect() as control:
            control.autocommit = True
            self.connection_params = {
                **control.info.get_parameters(),
                "password": control.info.password,
                "dbname": self.dbname,
            }
            control.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(self.dbname)))
        self.addCleanup(self.drop_database)
        self.conn = self.connect()
        self.addCleanup(self.conn.close)
        migrations = Path(__file__).resolve().parents[1] / "db"
        with self.conn.transaction():
            for name in ("init.sql", "002_api.sql", "003_stream.sql"):
                self.conn.execute((migrations / name).read_text())

    def connect(self):
        return psycopg.connect(**self.connection_params, autocommit=True)

    def drop_database(self):
        with database.connect() as control:
            control.autocommit = True
            control.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(self.dbname)))

    def wait(self, predicate, description):
        deadline = monotonic() + 12
        while monotonic() < deadline:
            if predicate():
                return
            sleep(0.02)
        self.fail(f"Timeout waiting for {description}")

    def start_worker(self, clock):
        stop, errors = Event(), []

        def run():
            try:
                serve(self.settings, GRACE, stop, clock=clock, connect=self.connect, poll_seconds=0.02)
            except Exception as error:
                errors.append(error)

        thread = Thread(target=run, daemon=True)
        thread.start()
        self.addCleanup(self.stop_worker, stop, thread, errors)
        self.wait(
            lambda: errors or self.conn.execute(
                "SELECT 1 FROM stream_checkpoint WHERE mqtt_connected"
            ).fetchone(),
            "worker subscription",
        )
        self.assertFalse(errors, errors)
        return stop, thread, errors

    def stop_worker(self, stop, thread, errors):
        stop.set()
        thread.join(timeout=12)
        self.assertFalse(thread.is_alive(), "Worker failed to stop")
        self.assertFalse(errors, errors)

    @contextmanager
    def peer(self, username, password_env, subscriptions=()):
        peer = Connection(subscriptions)
        peer.client.username_pw_set(username, os.environ[password_env])
        peer.client.connect(self.settings.host, self.settings.port)
        peer.client.loop_start()
        try:
            wait_for(peer.ready, 10, f"MQTT peer {username} failed to connect")
            yield peer
        finally:
            peer.client.disconnect()
            peer.client.loop_stop()

    def published_alerts(self):
        return self.conn.execute(
            "SELECT COUNT(*) FROM stream_outbox WHERE published_at IS NOT NULL"
        ).fetchone()[0]

    def test_restart_preserves_episode_and_recovers_queued_telemetry(self):
        stream.register_cows(self.conn, [f"C-{index:03d}" for index in range(1, 6)])
        with TemporaryDirectory() as output:
            generate("demo", Path(output))
            samples = list(frames(Path(output)))
        clock = Clock(samples[0][0])
        running = self.start_worker(clock)
        self.assertFalse(self.conn.execute("SELECT pg_try_advisory_lock(%s)", (WORKER_LOCK,)).fetchone()[0])

        with self.peer("stream_sensor", "STREAM_SENSOR_PASSWORD") as sensor, \
                self.peer("stream_reader", "STREAM_READER_PASSWORD", (self.settings.alerts_topic,)) as reader:
            for ts, packets in samples:
                if ts > ALERT_AT + 3 * STEP:
                    break
                clock.now = ts
                for packet in packets:
                    sensor.publish(self.settings.measurements_topic, packet.as_message())
                if ts == ALERT_AT + STEP:
                    # Отправка идёт, пока обработчик остановлен.
                    late = Measurement("C-003", ts - 5 * STEP, 100, 40, "ok")
                    sensor.publish(self.settings.measurements_topic, late.as_message())
                    sensor.publish(self.settings.measurements_topic, packets[0].as_message())
                    running = self.start_worker(clock)

                self.wait(lambda: self.conn.execute(
                    "SELECT COUNT(*) FROM stream_measurements WHERE ts = %s AND NOT late", (ts,)
                ).fetchone()[0] == len(packets), f"ingest {iso(ts)}")
                clock.now = ts + timedelta(seconds=GRACE)
                self.wait(lambda: self.conn.execute(
                    "SELECT processed_through FROM stream_checkpoint"
                ).fetchone()[0] == ts, f"checkpoint {iso(ts)}")

                if ts == ALERT_AT:
                    self.assertEqual(json.loads(reader.messages.get(timeout=10).payload), EXPECTED_ALERT)
                    self.wait(lambda: self.published_alerts() == 1, "outbox delivery")
                    self.stop_worker(*running)
                if ALERT_AT < ts:
                    expected = {12: "missing", 14: "no_data", 16: "normal"}[ts.hour]
                    self.assertEqual(stream.cow_statuses(self.conn, "C-003")[0]["status"], expected)

            self.wait(lambda: self.conn.execute(
                "SELECT late FROM stream_measurements WHERE cow_id = 'C-003' AND ts = %s",
                (dt("2026-12-01T02:00:00Z"),),
            ).fetchone() == (True,), "archived late reading")
            self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM alerts").fetchone(), (1,))
            self.assertEqual(self.published_alerts(), 1)
            self.assertTrue(reader.messages.empty())
            self.assertEqual(stream.queue_rows(stream.cow_statuses(self.conn), clock())[0]["window_status"], "open")

    def test_unpublished_alert_is_sent_after_startup(self):
        clock = Clock(ALERT_AT)
        stream.initialize(self.conn, clock(), GRACE)
        stream.register_cows(self.conn, ["C-001"])
        background = [[iso(ALERT_AT - index * STEP), 100.0, 40.0] for index in range(84, 0, -1)]
        self.conn.execute("UPDATE stream_cows SET history = %s", (Jsonb(background),))
        signal = Measurement("C-001", ALERT_AT, 160, 30, "ok")
        raw = json.dumps(signal.as_message()).encode()
        self.assertEqual(stream.ingest(self.conn, raw, clock()), "accepted")
        clock.now += timedelta(seconds=GRACE)
        self.assertTrue(stream.close_interval(self.conn, clock()))
        self.assertEqual(self.published_alerts(), 0)

        unavailable_broker = Mock()
        unavailable_broker.publish.side_effect = ConnectionError("broker unavailable")
        self.assertFalse(deliver_alert(self.conn, unavailable_broker))
        self.assertEqual(self.conn.execute("SELECT attempts FROM stream_outbox").fetchone(), (1,))
        self.assertIsNone(stream.next_alert(self.conn))
        self.conn.execute("UPDATE stream_outbox SET next_attempt_at = NOW()")

        with self.peer("stream_reader", "STREAM_READER_PASSWORD", (self.settings.alerts_topic,)) as reader:
            self.start_worker(clock)
            self.assertEqual(json.loads(reader.messages.get(timeout=10).payload), EXPECTED_ALERT)
            self.wait(lambda: self.published_alerts() == 1, "recovered outbox delivery")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM alerts").fetchone(), (1,))
