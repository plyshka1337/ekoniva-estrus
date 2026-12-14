import json
import os
import unittest
from base64 import b64encode
from datetime import datetime
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from pydantic import ValidationError
from ekoniva.integration_1c import ExportDetails, MockUnavailable, send_application


class OneCClientTests(unittest.TestCase):
    def setUp(self):
        self.payload = {"cow_id": "C-001", "alert_ts": "2026-12-01T10:00:00+00:00"}
        self.ids = [str(uuid4()), str(uuid4())]

    def response(self, status, result):
        connection = patch("ekoniva.integration_1c.HTTPConnection")
        client = connection.start()
        self.addCleanup(connection.stop)
        reply = client.return_value.getresponse.return_value
        reply.status = status
        reply.read.return_value = json.dumps(result).encode()
        env = patch.dict(os.environ, {"ONEC_SERVICE_TOKEN": "unit-test-only"})
        env.start()
        self.addCleanup(env.stop)
        return client

    def test_created_response(self):
        client = self.response(201, {**self.payload, "status": "created",
            "technician_task_id": self.ids[0], "semen_order_id": self.ids[1]})
        self.assertEqual(send_application(self.payload), ("created", *self.ids))
        client.return_value.close.assert_called_once()

    def test_reject_invalid_response(self):
        self.response(201, {**self.payload, "status": "created", "technician_task_id": "invalid"})
        with self.assertRaises(MockUnavailable):
            send_application(self.payload)

    def test_remote_failure(self):
        client = self.response(503, {})
        with self.assertRaises(MockUnavailable):
            send_application(self.payload)
        client.return_value.close.assert_called_once()

    def test_unconfigured(self):
        with patch.dict(os.environ, {"ONEC_SERVICE_TOKEN": ""}), \
             patch("ekoniva.integration_1c.HTTPConnection") as client:
            with self.assertRaises(MockUnavailable):
                send_application(self.payload)
            client.assert_not_called()

    def test_details_validation(self):
        self.assertEqual(ExportDetails(semen_code="DEMO-01", quantity=1).quantity, 1)
        for data in ({"semen_code": "", "quantity": 1}, {"semen_code": "DEMO-01", "quantity": 0},
                     {"semen_code": "DEMO-01", "quantity": "1"}):
            with self.subTest(data=data), self.assertRaises(ValidationError):
                ExportDetails(**data)


@unittest.skipUnless(os.getenv("RUN_ONEC_TESTS") == "1", "Requires isolated demo with 1C overlay")
class OneCEndToEndTests(unittest.TestCase):
    route = "/alerts/C-001/export-1c?alert_ts=2026-12-01T10:00:00Z"
    details = {"semen_code": "DEMO-01", "quantity": 1}

    def request(self, route, role=None, method="POST", data=None):
        headers = {}
        if role:
            password = os.environ[f"API_{role.upper()}_PASSWORD"]
            headers["Authorization"] = "Basic " + b64encode(f"{role}:{password}".encode()).decode()
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = Request(os.environ["API_TEST_URL"].rstrip("/") + route, method=method,
                      headers=headers, data=json.dumps(data).encode() if data is not None else None)
        try:
            with urlopen(req, timeout=20) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_authentication_and_roles(self):
        self.assertEqual(self.request(self.route, data=self.details)[0], 401)
        self.assertEqual(self.request(self.route, "manager", data=self.details)[0], 403)

    def test_export_repeat_conflict_and_audit(self):
        from ekoniva import database
        self.assertEqual(self.request("/alerts/C-001/confirm?alert_ts=2026-12-01T10:00:00Z", "technician")[0], 200)
        status, first = self.request(self.route, "technician", data=self.details)
        self.assertIn(status, (200, 201))  # repeated test run is safe
        status, repeat = self.request(self.route, "zootechnician", data=self.details)
        self.assertEqual(status, 200)
        self.assertEqual(repeat["status"], "already_created")
        for key in ("technician_task_id", "semen_order_id"):
            self.assertEqual(first[key], repeat[key])
        self.assertEqual(self.request(self.route, "technician", data={**self.details, "quantity": 2})[0], 409)
        with database.connect() as conn:
            rows = conn.execute("SELECT technician_task_id, semen_order_id FROM onec_exports WHERE cow_id=%s AND alert_ts=%s",
                                ("C-001", datetime.fromisoformat("2026-12-01T10:00:00+00:00"))).fetchall()
        self.assertEqual(rows, [(first["technician_task_id"], first["semen_order_id"])])
        # Ask the mock directly with the identical payload; it must return the same two IDs.
        remote = send_application({**self.details, "cow_id": "C-001", "alert_ts": "2026-12-01T10:00:00+00:00",
            "window_start": "2026-12-01T12:00:00+00:00", "window_end": "2026-12-01T20:00:00+00:00"})
        self.assertEqual(remote, ("already_created", first["technician_task_id"], first["semen_order_id"]))
        status, audit = self.request("/audit", "admin", method="GET")
        self.assertEqual(status, 200)
        outcomes = {r["outcome"] for r in audit if r["action"] == "export_1c" and r["cow_id"] == "C-001"}
        self.assertTrue({"already_created", "conflict"}.issubset(outcomes))
