"""Генерация входа из сценариев Камилы и выдача кадров модельного времени."""

import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from reference.evaluate import dt, iso, read
from reference.generate_examples import SCENARIOS, make
from reference.reference_detector import HISTORY, STEP

from .detector import Measurement


def generate(scenario: str, out: Path):
    seed, specs = SCENARIOS[scenario]
    out = out.resolve()
    make(out.name, specs, seed, root=out.parent)
    metadata = dict(
        scenario=scenario, seed=seed, step_hours=2, history_days=7,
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
