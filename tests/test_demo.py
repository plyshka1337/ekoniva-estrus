import io
import os
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import HTTPException, Response

from ekoniva.__main__ import run
from ekoniva.api import demo_run


class DemoSnapshotTests(unittest.TestCase):
    def test_browser_snapshot_matches_demo_outputs(self):
        with TemporaryDirectory() as directory:
            with redirect_stdout(io.StringIO()):
                run("demo", "local", 0, Path(directory))
            with patch.dict(os.environ, {"DEMO_RUN_DIR": directory}):
                response = Response()
                snapshot = demo_run(response, {"role": "technician"})
                self.assertFalse(demo_run(Response(), {"role": "manager"})["can_confirm"])

        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertTrue(snapshot["can_confirm"])
        self.assertEqual(snapshot["step_hours"], 2)
        self.assertEqual(snapshot["alert_keys"], [
            {"cow_id": "C-001", "alert_ts": "2026-12-01T10:00:00Z"},
        ])
        self.assertEqual(snapshot["metrics"], {
            "true_events": 2, "TP": 1, "FP": 0, "FN": 1, "window_hits": 1, "recommendations": 1,
        })
        steps = {step["ts"]: {row["cow_id"]: row for row in step["cows"]} for step in snapshot["steps"]}
        for hour, status in ((12, "missing"), (14, "no_data"), (16, "normal")):
            self.assertEqual(steps[f"2026-12-01T{hour:02d}:00:00Z"]["C-003"]["status"], status)
        self.assertEqual(steps["2026-12-01T20:00:00Z"]["C-001"]["window_status"], "open")
        self.assertEqual(steps["2026-12-01T22:00:00Z"]["C-001"]["window_status"], "expired")

    def test_snapshot_reports_unavailable_outputs(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {"DEMO_RUN_DIR": directory}):
            with self.assertRaises(HTTPException) as raised:
                demo_run(Response(), {"role": "technician"})
        self.assertEqual(raised.exception.status_code, 503)
