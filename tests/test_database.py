import os
import unittest
from uuid import uuid4

from ekoniva.detector import Measurement, Alert
from ekoniva.evaluate import dt


@unittest.skipUnless(
    os.getenv("RUN_DB_TESTS") == "1",
    "Для проверки PostgreSQL установите RUN_DB_TESTS=1",
)
class DatabaseTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from ekoniva import database

        cls.db = database

    def setUp(self):
        self.conn = self.db.connect()
        self.cow_id = f"DB-TEST-{uuid4().hex}"

        self.addCleanup(self.conn.close)
        self.addCleanup(self.conn.rollback)

    def test_readings(self):
        ts = dt("2026-12-01T10:00:00Z")

        measurement = Measurement(
            self.cow_id, ts, 160, 30, "ok"
        )

        self.assertTrue(
            self.db.save_reading(self.conn, measurement)
        )
        self.assertFalse(
            self.db.save_reading(self.conn, measurement)
        )

        conflicting = Measurement(
            self.cow_id, ts, 200, 30, "ok"
        )

        with self.assertRaisesRegex(ValueError, "Конфликт"):
            self.db.save_reading(self.conn, conflicting)

        earlier = Measurement(
            self.cow_id,
            dt("2026-12-01T08:00:00Z"),
            100, 40, "ok",
        )

        self.assertTrue(
            self.db.save_reading(self.conn, earlier)
        )

        self.assertEqual(
            self.db.get_readings(self.conn, self.cow_id),
            [earlier, measurement],
        )

    def test_alerts(self):
        alert = Alert(
            self.cow_id,
            dt("2026-12-01T10:00:00Z"),
            dt("2026-12-01T08:00:00Z"),
        )

        self.assertTrue(
            self.db.save_alert(self.conn, alert)
        )
        self.assertFalse(
            self.db.save_alert(self.conn, alert)
        )

        conflicting = Alert(
            self.cow_id, alert.alert_ts, None
        )

        with self.assertRaisesRegex(ValueError, "Конфликт"):
            self.db.save_alert(self.conn, conflicting)

        self.assertEqual(
            self.db.get_alerts(self.conn, self.cow_id),
            [alert.as_message()],
        )

    def test_missing_values(self):
        ts = dt("2026-12-01T10:00:00Z")

        measurement = Measurement(
            self.cow_id, ts, None, None, "bad"
        )
        alert = Alert(self.cow_id, ts, None)

        self.assertTrue(
            self.db.save_reading(self.conn, measurement)
        )
        self.assertFalse(
            self.db.save_reading(self.conn, measurement)
        )

        self.assertTrue(
            self.db.save_alert(self.conn, alert)
        )
        self.assertFalse(
            self.db.save_alert(self.conn, alert)
        )

        self.assertEqual(
            self.db.get_readings(self.conn, self.cow_id),
            [measurement],
        )
        self.assertEqual(
            self.db.get_alerts(self.conn, self.cow_id),
            [alert.as_message()],
        )

    def test_empty_history(self):
        self.assertEqual(
            self.db.get_readings(self.conn, self.cow_id),
            [],
        )
        self.assertEqual(
            self.db.get_alerts(self.conn, self.cow_id),
            [],
        )
