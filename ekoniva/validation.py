import json
import math

from .detector import Measurement


def validate_measurement(raw):
    payload = json.loads(raw)
    measurement = Measurement.from_message(payload)

    activity = measurement.activity
    rumination = measurement.rumination

    if activity is not None:
        if not math.isfinite(activity) or activity < 0:
            raise ValueError("Invalid activity")

    if rumination is not None:
        if not math.isfinite(rumination) or not 0 <= rumination <= 120:
            raise ValueError("Invalid rumination")

    if not measurement.quality_flag.strip():
        raise ValueError("Empty quality flag")

    return measurement