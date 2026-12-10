"""Исторические срезы и оценка последнего прогона."""

import json

from .evaluate import evaluate, read


def load_run(directory):
    before = directory.stat()
    scenario = json.loads((directory / "scenario.json").read_text(encoding="utf-8"))
    step_hours = scenario["step_hours"]
    if type(step_hours) is not int or step_hours <= 0:
        raise ValueError("Некорректный модельный интервал")
    exposure = read(directory / "exposure.csv")
    unlabeled = scenario.get("evaluation") == "unlabeled"
    truth = None if unlabeled else read(directory / "truth.csv")
    alerts = read(directory / "alerts.csv")
    statuses = read(directory / "statuses.csv")
    after = directory.stat()
    if (before.st_ino, before.st_mtime_ns) != (after.st_ino, after.st_mtime_ns) or not statuses:
        raise ValueError("Выгрузка обновляется или не содержит статусов")

    metrics, detail = ({}, []) if truth is None else evaluate(truth, alerts, exposure)
    steps = {}
    for row in statuses:
        steps.setdefault(row.pop("ts"), []).append(row)

    return {
        "step_hours": step_hours,
        "data_kind": "file_replay" if scenario.get("scenario") == "external_replay" else "synthetic",
        "source": scenario.get("source"),
        "packets": scenario.get("packets"),
        "daily_profile": scenario.get("daily_profile"),
        "steps": [{"ts": ts, "cows": steps[ts]} for ts in sorted(steps)],
        "alert_keys": [{"cow_id": row["cow_id"], "alert_ts": row["alert_ts"]} for row in alerts],
        "matches": detail,
        "metrics": None if unlabeled else {key: metrics[key] for key in (
            "true_events", "TP", "FP", "FN", "window_hits", "recommendations"
        )},
    }
