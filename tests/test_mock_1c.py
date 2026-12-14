import os
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import ValidationError

from ekoniva.mock_1c import Application, create_application, health, require_service


class Mock1CTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "mock.sqlite"
        env = patch.dict(os.environ, {"ONEC_DB_PATH": str(self.path), "ONEC_SERVICE_TOKEN": "unit-test-only"})
        env.start()
        self.addCleanup(env.stop)
        self.data = dict(cow_id="C-001", alert_ts="2026-12-01T10:00:00Z",
                         window_start="2026-12-01T12:00:00Z", window_end="2026-12-01T20:00:00Z",
                         semen_code="DEMO-01", quantity=1)

    def send(self, **changes):
        response = Response()
        result = create_application(Application(**{**self.data, **changes}), response)
        return response.status_code, result

    def count(self):
        with closing(sqlite3.connect(self.path)) as conn:
            return conn.execute("SELECT count(*) FROM applications").fetchone()[0]

    def test_create_and_repeat(self):
        code, first = self.send()
        self.assertEqual(code, 201)
        code, repeat = self.send()
        self.assertEqual(code, 200)
        self.assertEqual(repeat["status"], "already_created")
        for key in ("technician_task_id", "semen_order_id"):
            self.assertEqual(first[key], repeat[key])
        self.assertEqual(self.count(), 1)

    def test_equivalent_timestamp(self):
        self.send()
        self.assertEqual(self.send(alert_ts="2026-12-01T13:00:00+03:00")[0], 200)
        self.assertEqual(self.count(), 1)

    def test_changed_details_rejected(self):
        self.send()
        with self.assertRaises(HTTPException) as raised:
            self.send(quantity=2)
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(self.count(), 1)

    def test_concurrent_requests(self):
        health()
        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(lambda _: self.send(), range(4)))
        self.assertEqual(sorted(code for code, _ in results), [200, 200, 200, 201])
        self.assertEqual(len({result["semen_order_id"] for _, result in results}), 1)
        self.assertEqual(self.count(), 1)

    def test_invalid_payload(self):
        for changes in ({"quantity": 0}, {"quantity": "1"}, {"alert_ts": "2026-12-01T10:00:00"},
                        {"window_end": "2026-12-01T11:00:00Z"}, {"semen_code": ""}):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                self.send(**changes)

    def test_service_authentication(self):
        require_service(HTTPAuthorizationCredentials(scheme="Bearer", credentials="unit-test-only"))
        for credentials in (None, HTTPAuthorizationCredentials(scheme="Bearer", credentials="incorrect")):
            with self.assertRaises(HTTPException) as raised:
                require_service(credentials)
            self.assertEqual(raised.exception.status_code, 401)
        with patch.dict(os.environ, {"ONEC_SERVICE_TOKEN": ""}):
            with self.assertRaises(HTTPException) as raised:
                require_service(None)
            self.assertEqual(raised.exception.status_code, 503)

    def test_new_alert_creates_new_application(self):
        self.send()
        self.assertEqual(self.send(alert_ts="2026-12-01T11:00:00Z")[0], 201)
        self.assertEqual(self.count(), 2)
