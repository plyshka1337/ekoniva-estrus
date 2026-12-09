import json
import unittest

from ekoniva.validation import validate_measurement


class ValidationTests(unittest.TestCase):

    def setUp(self):
        self.payload = {
            "cow_id": "C-001",
            "ts": "2026-12-01T10:00:00Z",
            "activity": 100,
            "rumination": 40,
            "quality_flag": "ok",
        }

    def validate(self):
        return validate_measurement(json.dumps(self.payload))

    def test_valid_measurement(self):
        self.assertEqual(self.validate().cow_id, "C-001")

    def test_invalid_json(self):
        with self.assertRaises(ValueError):
            validate_measurement("invalid json")

    def test_missing_field(self):
        del self.payload["activity"]
        with self.assertRaises(ValueError):
            self.validate()

    def test_negative_activity(self):
        self.payload["activity"] = -10
        with self.assertRaises(ValueError):
            self.validate()

    def test_invalid_rumination(self):
        self.payload["rumination"] = 150
        with self.assertRaises(ValueError):
            self.validate()

    def test_invalid_timestamp(self):
        self.payload["ts"] = "invalid"
        with self.assertRaises(ValueError):
            self.validate()

    def test_invalid_type(self):
        self.payload["activity"] = "100"
        with self.assertRaises(ValueError):
            self.validate()

    def test_nan_activity(self):
        self.payload["activity"] = float("nan")
        with self.assertRaises(ValueError):
            self.validate()

    def test_missing_values(self):
        self.payload["activity"] = None
        self.payload["rumination"] = None
        self.assertFalse(self.validate().valid)

    def test_empty_quality_flag(self):
        self.payload["quality_flag"] = ""
        with self.assertRaises(ValueError):
            self.validate()