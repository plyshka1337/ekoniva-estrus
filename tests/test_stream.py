import tempfile
import unittest
from pathlib import Path

from ekoniva.detector import Alert, Measurement, StreamDetector
from ekoniva.simulator import frames, generate, timeline
from reference.evaluate import H, dt, iso, read
from reference.reference_detector import HISTORY, STATUS_FIELDS, STEP, detect

START = dt("2026-12-01T00:00:00Z")
FIXTURES = Path(__file__).resolve().parents[1] / "reference"


class StreamTests(unittest.TestCase):
    def test_demo_and_stress_match_archive(self):
        for scenario in ("demo", "stress"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                out = Path(directory) / scenario
                generate(scenario, out)
                for name in ("measurements.csv", "truth.csv", "exposure.csv"):
                    self.assertEqual((out / name).read_bytes(), (FIXTURES / scenario / name).read_bytes())
                expected_alerts, expected_status = detect(
                    read(out / "measurements.csv"), read(out / "exposure.csv")
                )
                cow_ids, start, _ = timeline(out)
                detector = StreamDetector(cow_ids, start)
                alerts, statuses = [], []
                for ts, packets in frames(out):
                    for packet in packets:
                        detector.submit(packet)
                    for observation in detector.tick(ts):
                        row = observation.as_csv_row()
                        statuses.append({key: row[key] if row[key] is not None else ""
                                         for key in STATUS_FIELDS})
                        if observation.alert:
                            alerts.append(observation.alert.as_message())

                def by_cow_and_time(rows, time_key):
                    return sorted(rows, key=lambda row: (row["cow_id"], row[time_key]))

                self.assertEqual(by_cow_and_time(alerts, "alert_ts"),
                                 by_cow_and_time(expected_alerts, "alert_ts"))
                self.assertEqual(by_cow_and_time(statuses, "ts"), expected_status)

    def test_minimum_history_is_per_cow_and_excludes_current_packet(self):
        detector = StreamDetector(["ready", "warming"], START)
        ts = START - HISTORY + STEP
        for index in range(84):
            if index >= 24:
                detector.submit(Measurement("ready", ts, 100, 40, "ok"))
            if index >= 25:
                detector.submit(Measurement("warming", ts, 100, 40, "ok"))
            self.assertEqual(detector.tick(ts), [])
            ts += STEP

        for cow in ("ready", "warming"):
            detector.submit(Measurement(cow, ts, 130, 36, "ok"))
        ready, warming = detector.tick(ts)
        self.assertEqual((ready.baseline_activity, ready.baseline_rumination), (100, 40))
        self.assertIsNotNone(ready.alert)
        self.assertEqual(warming.status, "insufficient_history")
        self.assertIsNone(warming.alert)

    def warm_detector(self):
        detector = StreamDetector(["cow"], START)
        for _ in range(84):
            ts = detector.now + STEP
            detector.submit(Measurement("cow", ts, 100, 40, "ok"))
            detector.tick(ts)
        return detector

    def send(self, detector, signal=False):
        ts = detector.now + STEP
        activity, rumination = (160, 30) if signal else (100, 40)
        detector.submit(Measurement("cow", ts, activity, rumination, "ok"))
        return detector.tick(ts)[0]

    def test_duplicates_and_recovery_with_interrupted_streak(self):
        detector = self.warm_detector()
        first = self.send(detector, signal=True)
        self.assertIsNotNone(first.alert)
        packet = Measurement("cow", first.ts, 160, 30, "ok")
        detector.submit(packet)
        self.assertEqual(detector.tick(first.ts), [])
        with self.assertRaisesRegex(ValueError, "Конфликт"):
            detector.submit(Measurement("cow", first.ts, 165, 30, "ok"))

        self.assertEqual(self.send(detector).status, "recovery")
        self.assertEqual(detector.tick(detector.now + STEP)[0].status, "missing")
        self.assertEqual(self.send(detector).status, "recovery")
        self.assertIsNone(self.send(detector, signal=True).alert)
        for _ in range(2):
            self.assertEqual(self.send(detector).status, "recovery")
        self.assertIsNotNone(self.send(detector, signal=True).alert)

    def test_clock_advances_with_no_packets_and_expires_the_window(self):
        detector = self.warm_detector()
        first = self.send(detector, signal=True)
        observed = {}
        for hours in range(2, 15, 2):
            status = detector.tick(first.ts + hours * H)[0]
            observed[hours] = (status.status, status.as_csv_row()["window_status"])
        self.assertEqual(observed[10], ("missing", "open"))
        self.assertEqual(observed[12], ("missing", "expired"))
        self.assertEqual(observed[14], ("no_data", "expired"))
        self.assertIsNotNone(self.send(detector, signal=True).alert)

    def test_quality_flag_and_invalid_values(self):
        detector = self.warm_detector()
        for activity, rumination, flag in [(160, 30, "bad"), (None, None, "ok"), (160, 121, "ok")]:
            ts = detector.now + STEP
            packet = Measurement.from_message(dict(
                cow_id="cow", ts=iso(ts), activity=activity, rumination=rumination, quality_flag=flag,
            ))
            detector.submit(packet)
            observation = detector.tick(ts)[0]
            self.assertEqual(observation.status, "missing")
            self.assertIsNone(observation.alert)

    def test_fallback_window(self):
        alert = Alert("cow", START, None)
        self.assertEqual(alert.window_source, "fallback_no_start")
        self.assertIsNone(alert.as_message()["estrus_start_est"])
        self.assertEqual((alert.window_start, alert.window_end), (START + 4 * H, START + 16 * H))
        self.assertEqual(alert.window_status(START), "upcoming")
        self.assertEqual(alert.window_status(START + 16 * H), "open")
        self.assertEqual(alert.window_status(START + 18 * H), "expired")
