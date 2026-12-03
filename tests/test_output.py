import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ekoniva.evaluate import read
from ekoniva.output import regenerate


class OutputTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.out = self.root / "runs"

    def run_scenario(self, scenario, check=True):
        return subprocess.run(
            [sys.executable, "-m", "ekoniva", "local", "--scenario", scenario, "--out", str(self.out)],
            check=check, capture_output=True, text=True,
        )

    def test_next_successful_run_replaces_generated_files(self):
        self.run_scenario("demo")
        self.assertEqual(len(read(self.out / "alerts.csv")), 1)
        (self.out / "evaluation").mkdir()
        (self.out / "evaluation" / "metrics.json").write_text("{}", encoding="utf-8")

        self.run_scenario("stress")
        self.assertEqual(len(read(self.out / "alerts.csv")), 4)
        self.assertFalse((self.out / "evaluation").exists())
        self.assertEqual(list(self.root.iterdir()), [self.out])

    def test_unknown_files_are_preserved(self):
        self.run_scenario("demo")
        alerts = (self.out / "alerts.csv").read_bytes()
        notes = self.out / "notes.md"
        notes.write_text("Рабочие заметки", encoding="utf-8")

        result = self.run_scenario("stress", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("посторонний файл", result.stderr)
        self.assertEqual(notes.read_text(encoding="utf-8"), "Рабочие заметки")
        self.assertEqual((self.out / "alerts.csv").read_bytes(), alerts)

    def test_failed_generation_leaves_last_run(self):
        self.run_scenario("demo")
        alerts = (self.out / "alerts.csv").read_bytes()

        with self.assertRaises(RuntimeError):
            with regenerate(self.out) as pending:
                pending.mkdir()
                (pending / "alerts.csv").write_text("Неполная выгрузка", encoding="utf-8")
                raise RuntimeError("Сбой прогона")

        self.assertEqual((self.out / "alerts.csv").read_bytes(), alerts)
        self.assertEqual(list(self.root.iterdir()), [self.out])

    def test_incomplete_output_leaves_last_run(self):
        self.run_scenario("demo")
        alerts = (self.out / "alerts.csv").read_bytes()

        with self.assertRaises(ValueError):
            with regenerate(self.out) as pending:
                pending.mkdir()
                (pending / "alerts.csv").write_text("Неполная выгрузка", encoding="utf-8")

        self.assertEqual((self.out / "alerts.csv").read_bytes(), alerts)
