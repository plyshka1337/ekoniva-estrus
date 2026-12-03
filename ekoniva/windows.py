"""Очередь окон осеменения на заданный момент модельного времени."""

import argparse
from pathlib import Path

from .evaluate import H, dt, read, write

ALERT_FIELDS = ["cow_id", "alert_ts", "estrus_start_est", "window_start", "window_end"]
QUEUE_FIELDS = ["rank", *ALERT_FIELDS, "window_status"]
WINDOW_STATUSES = ("open", "upcoming", "expired", "no_window")
WINDOW_MIN_H = 4
WINDOW_MAX_H = 12
FALLBACK_MAX_H = 16


def recommendation(alert_time, estimated_start=None):
    if estimated_start is None:
        return alert_time + WINDOW_MIN_H * H, alert_time + FALLBACK_MAX_H * H
    return estimated_start + WINDOW_MIN_H * H, estimated_start + WINDOW_MAX_H * H


def priority_key(alert, now):
    if not alert.get("window_start") or not alert.get("window_end"):
        return 3, now, alert["cow_id"]
    start, end = dt(alert["window_start"]), dt(alert["window_end"])
    if now > end:
        return 2, end, alert["cow_id"]
    status = 0 if start <= now else 1
    return status, end, alert["cow_id"]


def rank_windows(cow_ids, alerts, now):
    latest = {cow_id: {"cow_id": cow_id} for cow_id in cow_ids}
    for alert in alerts:
        cow_id = alert["cow_id"]
        issued = dt(alert["alert_ts"])
        if cow_id not in latest or issued > now:
            continue
        previous = latest[cow_id].get("alert_ts")
        if previous is None or issued > dt(previous):
            latest[cow_id] = alert

    queue = sorted((priority_key(alert, now), alert) for alert in latest.values())
    return [
        dict(
            {field: alert.get(field) for field in ALERT_FIELDS},
            rank=rank, window_status=WINDOW_STATUSES[key[0]],
        )
        for rank, (key, alert) in enumerate(queue, start=1)
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--alerts", type=Path, required=True)
    parser.add_argument("--exposure", type=Path, required=True)
    parser.add_argument("--at", type=dt, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    cows = [
        row["cow_id"] for row in read(args.exposure)
        if dt(row["start"]) <= args.at <= dt(row["end"])
    ]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    write(args.out, QUEUE_FIELDS, rank_windows(cows, read(args.alerts), args.at))


if __name__ == "__main__":
    main()
