"""Генерация входа из сценариев Камилы и выдача кадров модельного времени."""

import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from random import Random

from .detector import HISTORY, MEASUREMENT_FIELDS, STEP, Measurement
from .evaluate import H, dt, iso, read, write

START = datetime(2026, 12, 1, tzinfo=timezone.utc)
EXPOSURE = timedelta(days=21)

# Для каждой коровы задаются нормы, события, сбои связи, всплески и флаг шума.
SCENARIOS = {
    "demo": (20261201, [
        ("C-001", 100, 40, [(8, 10, .6, -.25)], [], [], False),
        ("C-002", 100, 40, [(8, 10, .08, -.05)], [], [], False),
        ("C-003", 100, 40, [], [(2, 14)], [], False),
        ("C-004", 100, 40, [], [], [], True),
        ("C-005", 100, 40, [], [], [(8, 4, .6, 0)], False),
    ]),
    "stress": (20261202, [
        ("S-001", 110, 45, [(9, 9, .55, -.22)], [], [], True),
        ("S-002", 85, 36, [(31, 11, .35, -.12)], [], [], True),
        ("S-003", 120, 50, [(65, 10, .08, -.05)], [], [], True),
        ("S-004", 100, 40, [(81, 10, .6, -.25)], [(78, 96)], [], True),
        ("S-005", 95, 42, [], [], [(109, 6, .6, -.25)], True),
        ("S-006", 105, 38, [], [], [(121, 6, .6, 0)], True),
        ("S-007", 130, 55, [(139, 12, .65, -.3)], [(142, 144)], [], True),
        ("S-008", 75, 30, [], [], [], True),
    ]),
}


def generate(scenario: str, out: Path):
    seed, specs = SCENARIOS[scenario]
    rng = Random(seed)
    step_hours = STEP // H
    hours = range(-(HISTORY // H) + step_hours, EXPOSURE // H + 1, step_hours)
    measurements, truth, exposure = [], [], []

    for cow_id, base_a, base_r, events, outages, spikes, noise in specs:
        exposure.append(dict(cow_id=cow_id, start=iso(START), end=iso(START + EXPOSURE)))
        for start_hour, duration, _, _ in events:
            truth.append(dict(
                cow_id=cow_id,
                estrus_start_true=iso(START + start_hour * H),
                estrus_end_true=iso(START + (start_hour + duration) * H),
                ovulation_true=iso(START + (start_hour + 28) * H),
            ))
        for hour in hours:
            if any(lo <= hour <= hi for lo, hi in outages):
                continue
            activity, rumination = base_a, base_r
            for start_hour, duration, change_a, change_r in events + spikes:
                overlap = min(hour, start_hour + duration) - max(hour - step_hours, start_hour)
                fraction = max(0, overlap) / step_hours
                activity += base_a * change_a * fraction
                rumination += base_r * change_r * fraction
            if noise:
                activity += rng.uniform(-8, 8)
                rumination += rng.uniform(-4, 4)
            measurements.append(dict(
                cow_id=cow_id, ts=iso(START + hour * H),
                activity=round(max(0, activity), 4),
                rumination=round(min(120, max(0, rumination)), 4), quality_flag="ok",
            ))

    out.mkdir(parents=True, exist_ok=True)
    write(out / "measurements.csv", MEASUREMENT_FIELDS, measurements)
    write(out / "truth.csv", ["cow_id", "estrus_start_true", "estrus_end_true", "ovulation_true"], truth)
    write(out / "exposure.csv", ["cow_id", "start", "end"], exposure)
    metadata = dict(
        scenario=scenario, seed=seed, step_hours=step_hours, history_days=HISTORY.days,
        cows=[
            dict(cow_id=cow, baseline_activity=a, baseline_rumination=r,
                 events=events, outages=outages, spikes=spikes, noise=noise)
            for cow, a, r, events, outages, spikes, noise in specs
        ],
    )
    (out / "scenario.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def timeline(out: Path):
    exposure = read(out / "exposure.csv")
    start = dt(exposure[0]["start"])
    end = dt(exposure[0]["end"])
    return [span["cow_id"] for span in exposure], start, end


def frames(out: Path):
    _, start, end = timeline(out)
    by_ts: dict[datetime, list[Measurement]] = defaultdict(list)
    for row in read(out / "measurements.csv"):
        packet = Measurement.from_message(dict(
            row, activity=float(row["activity"]), rumination=float(row["rumination"])
        ))
        by_ts[packet.ts].append(packet)
    ts = start - HISTORY + STEP
    while ts <= end:
        yield ts, by_ts.get(ts, ())
        ts += STEP
