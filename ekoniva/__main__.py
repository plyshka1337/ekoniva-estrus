"""Локальный прогон симуляции с MQTT или без брокера."""

import argparse
import json
import math
from pathlib import Path

from .detector import STATUS_FIELDS, StreamDetector
from .evaluate import write
from .output import regenerate
from .simulator import SCENARIOS, frames, generate, timeline
from .windows import ALERT_FIELDS


def run(scenario, mode, speed, out):
    generate(scenario, out)
    cow_ids, start, end = timeline(out)
    detector = StreamDetector(cow_ids, start)
    alerts = []
    statuses = []

    def record(observation):
        statuses.append(observation.as_csv_row())
        if observation.alert is not None:
            alert = observation.alert.as_message()
            alerts.append(alert)
            print(json.dumps(alert, ensure_ascii=False), flush=True)

    if mode == "mqtt-demo":
        from .mqtt import Settings, run_demo
        from . import database

        with database.connect() as conn:
            run_demo(
                Settings.from_env(),
                frames(out),
                speed,
                detector,
                end,
                record,
                db_conn=conn,
            )
    else:
        for ts, packets in frames(out):
            for packet in packets:
                detector.submit(packet)
            for observation in detector.tick(ts):
                record(observation)

    write(out / "alerts.csv", ALERT_FIELDS, alerts)
    write(out / "statuses.csv", STATUS_FIELDS + ["window_status", "window_source"], statuses)
    return len(alerts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    for mode in ("local", "mqtt-demo"):
        command = modes.add_parser(mode)
        command.add_argument("--scenario", choices=SCENARIOS, default="demo")
        command.add_argument("--out", type=Path, default=Path("runs"), help="Папка выгрузки (по умолчанию runs)")
        if mode == "mqtt-demo":
            command.add_argument(
                "--speed", type=float, default=0,
                help="Множитель модельного времени. 0 — без искусственной задержки",
            )
    args = parser.parse_args()
    speed = getattr(args, "speed", 0)
    if not math.isfinite(speed) or speed < 0:
        parser.error("--speed должен быть конечным неотрицательным числом")
    try:
        with regenerate(args.out) as pending:
            alert_count = run(args.scenario, args.mode, speed, pending)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Прогон остановлен. {error}\n")
    print(f"Алертов {alert_count}. Результаты в {args.out}")


if __name__ == "__main__":
    main()
