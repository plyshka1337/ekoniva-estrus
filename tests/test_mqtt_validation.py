import os
import unittest
from unittest.mock import Mock

from ekoniva.mqtt import Settings, connect, consume
from ekoniva.evaluate import dt


@unittest.skipUnless(
    os.getenv("RUN_MQTT_TESTS") == "1",
    "MQTT integration test disabled",
)
class MQTTValidationTests(unittest.TestCase):

    def test_invalid_packet_rejected(self):
        settings = Settings.from_env()

        start = dt("2026-12-01T08:00:00Z")
        end = dt("2026-12-01T10:00:00Z")

        detector = Mock()
        detector.now = start

        def tick(ts):
            detector.now = ts
            return []

        detector.tick.side_effect = tick

        invalid = {
            "cow_id": "C-001",
            "ts": "2026-12-01T10:00:00Z",
            "activity": -100,
            "rumination": 40,
            "quality_flag": "ok",
        }

        valid = dict(invalid)
        valid["activity"] = 100

        topics = (settings.measurements, settings.clock)

        with connect(settings, topics, role="detector") as receiver:
            with connect(settings, role="sensor") as sender:
                sender.publish(settings.measurements, invalid)
                sender.publish(settings.measurements, valid)
                sender.publish(
                    settings.clock,
                    {"ts": "2026-12-01T10:00:00Z"},
                )

                with self.assertLogs("ekoniva.mqtt", level="WARNING") as logs:
                    consume(
                        receiver,
                        settings,
                        detector,
                        end,
                        lambda observation: None,
                        10,
                    )

        detector.submit.assert_called_once()

        measurement = detector.submit.call_args.args[0]

        self.assertEqual(measurement.activity, 100)
        self.assertIn("rejected", logs.output[0])

        print("\nInvalid MQTT packet: REJECTED")
        print("Valid MQTT packet: ACCEPTED")
        print("MQTT processing: CONTINUED")