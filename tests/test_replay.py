import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from ekoniva.__main__ import process_frames
from ekoniva.demo import load_run
from ekoniva.detector import MEASUREMENT_FIELDS, Measurement, STEP
from ekoniva.evaluate import dt, read, write
from ekoniva.output import regenerate
from ekoniva.replay import Replay, fit_daily_profile, prepare_replay
from ekoniva.scanme import prepare
from ekoniva.simulator import generate


class ReplayTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        generate("demo", self.source)
        self.measurements = self.source / "measurements.csv"
        span = read(self.source / "exposure.csv")[0]
        self.start, self.end = dt(span["start"]), dt(span["end"])

    def test_unlabeled_replay_reproduces_alert_without_estimating_accuracy(self):
        out = self.root / "replay"
        for _ in range(2):
            subprocess.run([
                sys.executable, "-m", "ekoniva", "replay", "--measurements", str(self.measurements),
                "--start", self.start.isoformat(), "--end", self.end.isoformat(), "--out", str(out),
            ], check=True, capture_output=True)
        snapshot = load_run(out)
        self.assertEqual(snapshot["data_kind"], "file_replay")
        self.assertIsNone(snapshot["metrics"])
        self.assertFalse((out / "truth.csv").exists())
        self.assertEqual(snapshot["alert_keys"], [{"cow_id": "C-001", "alert_ts": "2026-12-01T10:00:00Z"}])

    def test_labeled_replay_collapses_identical_duplicates_and_preserves_known_truth(self):
        out = self.root / "replay"
        rows = read(self.measurements)
        write(self.measurements, MEASUREMENT_FIELDS, [*rows, rows[0]])
        with regenerate(out) as staged:
            job = prepare_replay(self.measurements, self.start, self.end, self.source / "truth.csv", "test", staged)
            with redirect_stdout(io.StringIO()):
                process_frames(job.cow_ids, job.start, job.end, job.frames(), False, 0, staged)
        self.assertEqual(load_run(out)["metrics"]["TP"], 1)
        self.assertEqual(json.loads((out / "scenario.json").read_text())["duplicate_rows"], 1)
        self.assertEqual(len(read(out / "measurements.csv")), len(rows))

    def test_conflicting_measurements_fail_before_saving_the_run(self):
        rows = read(self.measurements)
        conflict = {**rows[0], "activity": "0"}
        write(self.measurements, MEASUREMENT_FIELDS, [*rows, conflict])
        out = self.root / "replay"
        with self.assertRaisesRegex(ValueError, "Разные измерения"):
            prepare_replay(self.measurements, self.start, self.end, None, None, out)
        self.assertFalse(out.exists())

    def test_scanme_import_marks_bad_value_without_clipping(self):
        raw = self.root / "scanme.csv"
        raw.write_text(
            "ID,DateTime,Rumination,Activity\n"
            "1,2021-04-08 18:00:00,45,47\n"
            "1,2021-04-16 18:00:00,121,56\n", encoding="utf-8",
        )
        normalized = self.root / "measurements.csv"
        stats = prepare(raw, normalized)
        first, last = read(normalized)
        self.assertEqual(stats["out_of_range"], 1)
        self.assertEqual(first["ts"], "2021-04-08T18:00:00Z")
        self.assertEqual(last["rumination"], "")
        self.assertEqual(last["quality_flag"], "out_of_range")

    def test_daily_profile_fits_only_early_measurements(self):
        middle = self.start + timedelta(days=8)
        end = middle + timedelta(days=1)
        timestamps = [self.start + STEP + index * STEP for index in range(108)]
        packets = {
            ts: {"T-1": Measurement("T-1", ts, ts.hour + (500 if ts > middle else 20), 30, "ok")}
            for ts in timestamps
        }
        fit = fit_daily_profile(Replay(self.start, end, ["T-1"], packets), middle)["cows"]["T-1"]
        self.assertEqual(len(fit["hours"]), 12)
        self.assertEqual(fit["hours"][0]["activity"], 20)
        self.assertEqual(fit["fit_packets"], 96)
        self.assertEqual(fit["holdout_packets"], 12)
        self.assertEqual(fit["mae"]["activity"]["daily"], 480)
