"""Проверки протокола Камилы на выгрузках общего приложения."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ekoniva.detector import StreamDetector
from ekoniva.evaluate import dt, evaluate, read
from ekoniva.simulator import frames


class EvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        root = Path(directory.name)
        cls.demo = root / "demo"
        cls.stress = root / "stress"
        for scenario in (cls.demo, cls.stress):
            subprocess.run(
                [sys.executable, "-m", "ekoniva", "local", "--scenario", scenario.name,
                 "--out", str(scenario)],
                check=True, stdout=subprocess.DEVNULL,
            )

    def evaluate_run(self, run, alerts):
        metrics, _ = evaluate(read(run / "truth.csv"), alerts, read(run / "exposure.csv"))
        return metrics

    def test_demo(self):
        alerts = read(self.demo / "alerts.csv")
        self.assertEqual(alerts, [{
            "cow_id": "C-001",
            "alert_ts": "2026-12-01T10:00:00Z",
            "estrus_start_est": "2026-12-01T08:00:00Z",
            "window_start": "2026-12-01T12:00:00Z",
            "window_end": "2026-12-01T20:00:00Z",
        }])
        statuses = {
            row["ts"]: row["status"]
            for row in read(self.demo / "statuses.csv")
            if row["cow_id"] == "C-003"
        }
        self.assertEqual(statuses["2026-12-01T12:00:00Z"], "missing")
        self.assertEqual(statuses["2026-12-01T14:00:00Z"], "no_data")
        self.assertEqual(statuses["2026-12-01T16:00:00Z"], "normal")
        metrics = self.evaluate_run(self.demo, alerts)
        self.assertEqual((metrics["TP"], metrics["FP"], metrics["FN"]), (1, 0, 1))
        self.assertEqual(metrics["window_hits"], 1)
        self.assertEqual(metrics["delay_mean_h"], 2)

    def test_missing_history(self):
        span = read(self.demo / "exposure.csv")[0]
        cow_id, start = span["cow_id"], dt(span["start"])
        detector = StreamDetector([cow_id], start)
        observations = []
        for ts, packets in frames(self.demo):
            if ts >= start:
                for packet in packets:
                    if packet.cow_id == cow_id:
                        detector.submit(packet)
            observations.extend(detector.tick(ts))
            if len(observations) == 9:
                break
        self.assertEqual(observations[0].status, "insufficient_history")
        self.assertFalse(any(row.alert for row in observations))

    def test_duplicate_and_expired(self):
        alert, = read(self.demo / "alerts.csv")
        duplicate = dict(alert, alert_ts="2026-12-01T12:00:00Z", window_end="2026-12-01T12:00:00Z")
        alert.update(window_start="2026-12-01T08:00:00Z", window_end="2026-12-01T09:00:00Z")
        metrics = self.evaluate_run(self.demo, [alert, duplicate])
        self.assertEqual((metrics["TP"], metrics["FP"], metrics["FN"]), (1, 1, 1))
        self.assertEqual(metrics["expired_recommendations"], 1)
        self.assertEqual(metrics["window_hits"], 0)

    def test_empty(self):
        metrics = self.evaluate_run(self.demo, [])
        self.assertIsNone(metrics["precision"])
        self.assertIsNone(metrics["window_precision"])
        self.assertEqual(metrics["FN"], 2)

    def test_end_boundary_and_missing_start(self):
        alert, = read(self.demo / "alerts.csv")
        alert.update(
            alert_ts="2026-12-01T18:00:00Z", estrus_start_est="",
            window_start="2026-12-01T22:00:00Z", window_end="2026-12-02T10:00:00Z",
        )
        metrics = self.evaluate_run(self.demo, [alert])
        self.assertEqual((metrics["TP"], metrics["FP"]), (0, 1))
        loose = metrics["within_event_diagnostics"]
        self.assertEqual(loose["TP"], 1)
        self.assertEqual(loose["start_estimate_missing"], 1)
        self.assertEqual(loose["delay_mean_h"], 10)
        self.assertEqual(metrics["window_hits"], 0)

    def test_stress(self):
        metrics = self.evaluate_run(self.stress, read(self.stress / "alerts.csv"))
        self.assertEqual((metrics["TP"], metrics["FP"], metrics["FN"]), (2, 2, 3))
        loose = metrics["within_event_diagnostics"]
        self.assertEqual((loose["TP"], loose["FP"], loose["FN"]), (3, 1, 2))

    def test_tolerance_boundary(self):
        alert, = read(self.demo / "alerts.csv")
        alert.update(alert_ts="2026-12-01T14:00:00Z", estrus_start_est="2026-12-01T12:00:00Z")
        self.assertEqual(self.evaluate_run(self.demo, [alert])["TP"], 1)
        alert["estrus_start_est"] = "2026-12-01T12:01:00Z"
        metrics = self.evaluate_run(self.demo, [alert])
        self.assertEqual(metrics["TP"], 0)
        self.assertEqual(metrics["within_event_diagnostics"]["TP"], 1)
