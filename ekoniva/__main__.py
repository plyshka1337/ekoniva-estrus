"""Прогон симуляции или исторических измерений с MQTT или без брокера."""

import argparse
import json
import math
import os
from pathlib import Path

from .detector import STATUS_FIELDS, StreamDetector
from .evaluate import dt, write
from .output import regenerate
from .replay import prepare_replay
from .simulator import SCENARIOS, frames, generate, timeline
from .windows import ALERT_FIELDS


def run(scenario, mode, speed, out):
    generate(scenario, out)
    cow_ids, start, end = timeline(out)
    return process_frames(cow_ids, start, end, frames(out), mode == "mqtt-demo", speed, out)


def process_frames(cow_ids, start, end, input_frames, mqtt, speed, out, *, show_alerts=True):
    detector = StreamDetector(cow_ids, start)
    alerts = []
    statuses = []

    def record(observation):
        statuses.append(observation.as_csv_row())
        if observation.alert is not None:
            alert = observation.alert.as_message()
            alerts.append(alert)
            if show_alerts:
                print(json.dumps(alert, ensure_ascii=False), flush=True)

    if mqtt:
        from .mqtt import Settings, run_demo
        from . import database

        with database.connect() as conn:
            run_demo(
                Settings.from_env(),
                input_frames,
                speed,
                detector,
                end,
                record,
                db_conn=conn,
            )
    else:
        for ts, packets in input_frames:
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
    replay = modes.add_parser("replay", help="Прогнать подготовленный CSV по историческим часам")
    replay.add_argument("--measurements", type=Path, required=True)
    replay.add_argument("--start", type=dt, required=True, help="Начало экспозиции после прогрева")
    replay.add_argument("--end", type=dt, required=True, help="Последний двухчасовой шаг экспозиции")
    replay.add_argument("--truth", type=Path, help="Разметка охоты для той же экспозиции")
    replay.add_argument("--source", help="Краткое название открытого источника")
    replay.add_argument(
        "--calibration-end", type=dt, default=os.getenv("REPLAY_CALIBRATION_END") or None,
        help="Последняя отметка для подгонки суточного профиля измерений",
    )
    replay.add_argument("--mqtt", action="store_true", help="Использовать отдельный стенд MQTT и PostgreSQL")
    replay.add_argument("--speed", type=float, default=0, help="Множитель модельного времени с MQTT")
    replay.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    speed = getattr(args, "speed", 0)
    if not math.isfinite(speed) or speed < 0:
        parser.error("--speed должен быть конечным неотрицательным числом")
    try:
        with regenerate(args.out) as pending:
            if args.mode == "replay":
                prepared = prepare_replay(
                    args.measurements, args.start, args.end, args.truth, args.source, pending,
                    calibration_end=args.calibration_end,
                )
                alert_count = process_frames(
                    prepared.cow_ids, args.start, args.end, prepared.frames(), args.mqtt, speed, pending,
                    show_alerts=False,
                )
            else:
                alert_count = run(args.scenario, args.mode, speed, pending)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Прогон остановлен. {error}\n")
    print(f"Алертов {alert_count}. Результаты в {args.out}")


if __name__ == "__main__":
    main()
