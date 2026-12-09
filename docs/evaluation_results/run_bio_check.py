"""Generate a fixed 20-cow synthetic acceptance set and evaluate the archived detector."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from math import cos, pi
from pathlib import Path
from random import Random
import sys

START = datetime(2026, 12, 1, tzinfo=timezone.utc)
SEED = 20261208
HOURS = 21 * 24
# Group, baseline activity/rumination, signal (start, duration, relative changes),
# whether the signal is a true event, absent packet timestamps (inclusive), and activity drift.
CASES = [
    ("strong", 98, 39, (57.5, 8, .57, -.23), True, None, 0),
    ("strong", 115, 47, (83, 10, .50, -.22), True, None, 0),
    ("strong", 84, 36, (105.5, 12, .62, -.28), True, None, 0),
    ("strong", 128, 52, (131, 9, .48, -.20), True, None, 0),
    ("weak", 102, 44, (59, 10, .08, -.05), True, None, 0),
    ("weak", 95, 41, (86.5, 9, .16, -.07), True, None, 0),
    ("weak", 121, 54, (107, 11, .23, -.09), True, None, 0),
    ("weak", 88, 37, (133.5, 8, .28, -.10), True, None, 0),
    ("outage", 101, 42, (82.5, 10, .60, -.25), True, (80, 98), 0),
    ("outage", 117, 48, (105.5, 10, .53, -.22), True, (102, 120), 0),
    ("outage", 94, 39, (129.5, 12, .62, -.27), True, (126, 136), 0),
    ("outage", 110, 46, (153.5, 12, .55, -.22), True, (150, 156), 0),
    ("false_spike", 95, 42, (88, 6, .57, 0), False, None, 0),
    ("false_spike", 125, 54, (112.5, 8, .63, 0), False, None, 0),
    ("false_spike", 104, 43, (140.5, 6, .56, -.24), False, None, 0),
    ("false_spike", 87, 36, (170, 8, .60, -.26), False, None, 0),
    ("background", 107, 45, None, False, None, 0),
    ("background", 123, 51, None, False, None, 0),
    ("background", 89, 37, None, False, None, .18),
    ("background", 112, 49, None, False, None, .26),
]

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True, help="Unpacked ekoniva-estrus-main, commit 525c060")
    parser.add_argument("--out", type=Path, required=True, help="Output folder that does not yet exist")
    args = parser.parse_args()
    repo, out = args.repo.resolve(), args.out.resolve()
    sys.path.insert(0, str(repo))
    from ekoniva.detector import HISTORY, MEASUREMENT_FIELDS, STATUS_FIELDS, STEP, StreamDetector
    from ekoniva.evaluate import H, evaluate, iso, read, write
    from ekoniva.simulator import frames
    from ekoniva.windows import ALERT_FIELDS
    if (HISTORY.days, STEP // H) != (7, 2):
        parser.error("Use the reviewed archive, which uses 7 days of history and a 2-hour step")
    out.mkdir(parents=True, exist_ok=False)
    end = START + timedelta(hours=HOURS)
    cow_ids = [f"B-{num:03d}" for num in range(1, len(CASES) + 1)]
    measurements, truth, exposure, manifest = [], [], [], []
    for num, (cow_id, case) in enumerate(zip(cow_ids, CASES), 1):
        group, a0, r0, signal, true, outage, drift = case
        rng = Random(SEED + num)
        phase = rng.uniform(0, 2 * pi)
        exposure.append(dict(cow_id=cow_id, start=iso(START), end=iso(end)))
        truth_start = None
        if true:
            begin, duration, _, _ = signal
            truth_start = START + begin * H
            truth.append(dict(cow_id=cow_id, estrus_start_true=iso(truth_start),
                              estrus_end_true=iso(truth_start + duration * H),
                              ovulation_true=iso(truth_start + 28 * H)))
        manifest.append(dict(cow_id=cow_id, group=group, baseline_activity=a0,
                             baseline_rumination=r0, signal=signal, true_event=true,
                             outage=outage, activity_drift=drift))
        for hour in range(-166, HOURS + 1, 2):
            if outage is not None and outage[0] <= hour <= outage[1]:
                continue
            daily = cos((hour - 1) / 24 * 2 * pi + phase)
            activity = a0 * (1 + .05 * daily + drift * max(hour, 0) / HOURS)
            rumination = r0 * (1 - .035 * daily)
            if signal is not None:
                begin, duration, da, dr = signal
                share = max(0, min(hour, begin + duration) - max(hour - 2, begin)) / 2
                activity += a0 * da * share
                rumination += r0 * dr * share
            measurements.append(dict(
                cow_id=cow_id, ts=iso(START + hour * H),
                activity=round(max(0, activity + rng.uniform(-8, 8)), 4),
                rumination=round(max(0, min(120, rumination + rng.uniform(-4, 4))), 4),
                quality_flag="ok",
            ))
    write(out / "measurements.csv", MEASUREMENT_FIELDS, measurements)
    write(out / "truth.csv", ["cow_id", "estrus_start_true", "estrus_end_true", "ovulation_true"], truth)
    write(out / "exposure.csv", ["cow_id", "start", "end"], exposure)
    detector = StreamDetector(cow_ids, START)
    alerts, statuses = [], []
    for time, packets in frames(out):
        for packet in packets:
            detector.submit(packet)
        for obs in detector.tick(time):
            statuses.append(obs.as_csv_row())
            if obs.alert is not None:
                alerts.append(obs.alert.as_message())
    write(out / "alerts.csv", ALERT_FIELDS, alerts)
    write(out / "statuses.csv", STATUS_FIELDS + ["window_status", "window_source"], statuses)
    files = ["ekoniva/detector.py", "ekoniva/evaluate.py", "ekoniva/windows.py", "ekoniva/simulator.py"]
    (out / "scenario.json").write_text(json.dumps(dict(
        archive_commit="525c060748c96117b3b647a568f6a9416bf5862a", seed=SEED,
        exposure_days=21, history_days=HISTORY.days, step_hours=STEP//H,
        files_sha256={name: sha256((repo/name).read_bytes()).hexdigest() for name in files},
        cows=manifest,
    ), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    strict, details = evaluate(read(out/"truth.csv"), read(out/"alerts.csv"), read(out/"exposure.csv"))
    from ekoniva.evaluate import _evaluate
    _, diagnostic = _evaluate(read(out/"truth.csv"), read(out/"alerts.csv"), read(out/"exposure.csv"), False)
    (out / "metrics.json").write_text(json.dumps(strict, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    fields = ["cow_id", "outcome", "alert_ts", "true_start", "delay_h", "start_error_h",
              "recommendation_ts", "window_hit", "ampm_hit"]
    write(out/"matches.csv", fields, details)
    write(out/"matches_within_event.csv", fields, diagnostic)
    strict_by_cow, loose_by_cow = defaultdict(list), defaultdict(list)
    for row in details:
        strict_by_cow[row["cow_id"]].append(row)
    for row in diagnostic:
        loose_by_cow[row["cow_id"]].append(row)
    counts = Counter((row["cow_id"],row["status"]) for row in statuses)
    summary = []
    for cow in manifest:
        code = cow["cow_id"]
        outcome = strict_by_cow[code]
        loose = loose_by_cow[code]
        detected = next((row for row in loose if row["outcome"]=="TP"), None)
        summary.append(dict(cow_id=code, group=cow["group"], true_events=int(cow["true_event"]),
                            alerts=sum(row["outcome"]!="FN" for row in outcome),
                            strict_tp=sum(row["outcome"]=="TP" for row in outcome),
                            detected=int(detected is not None),
                            window_hit=detected["window_hit"] if detected else 0,
                            delay_h=detected["delay_h"] if detected else None,
                            onset_error_h=detected["start_error_h"] if detected else None,
                            no_data_steps=counts[(code,"no_data")]))
    write(out/"cow_summary.csv", list(summary[0]), summary)
    assert len(summary) == 20 and len(truth) == 12 and len(statuses) == 20*252
    assert sum(row["alerts"] for row in summary) == len(alerts)
    assert sum(row["window_hit"] for row in summary) == strict["window_timing_diagnostics"]["window_hits"]
    print(json.dumps(strict, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
