"""Локальный прогон симуляции с MQTT или без брокера."""

import argparse
import json
import math
from pathlib import Path

from reference.evaluate import write
from reference.generate_examples import SCENARIOS
from reference.reference_detector import ALERT_FIELDS, STATUS_FIELDS

from .detector import StreamDetector
from .simulator import frames, generate, timeline


def run(args):
    generate(args.scenario, args.out)
    cow_ids, start, end = timeline(args.out)
    detector = StreamDetector(cow_ids, start)
    alerts = []
    statuses = []

    def record(observation):
        statuses.append(observation.as_csv_row())
        if observation.alert is not None:
            alert = observation.alert.as_message()
            alerts.append(alert)
            print(json.dumps(alert, ensure_ascii=False), flush=True)

    if args.mode == "mqtt-demo":
        from .mqtt import Settings, run_demo

        run_demo(Settings.from_env(), frames(args.out), args.speed, detector, end, record)
    else:
        for ts, packets in frames(args.out):
            for packet in packets:
                detector.submit(packet)
            for observation in detector.tick(ts):
                record(observation)

    write(args.out / "alerts.csv", ALERT_FIELDS, alerts)
    write(args.out / "statuses.csv", STATUS_FIELDS + ["window_status", "window_source"], statuses)
    print(f"Алертов {len(alerts)}. Результаты в {args.out}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    for mode in ("local", "mqtt-demo"):
        command = modes.add_parser(mode)
        command.add_argument("--scenario", choices=SCENARIOS, default="demo")
        command.add_argument("--out", type=Path, required=True)
        if mode == "mqtt-demo":
            command.add_argument(
                "--speed", type=float, default=0,
                help="Множитель модельного времени. 0 — без искусственной задержки",
            )
    args = parser.parse_args()
    if args.mode == "mqtt-demo" and (not math.isfinite(args.speed) or args.speed < 0):
        parser.error("--speed должен быть конечным неотрицательным числом")
    if args.out.exists() and (not args.out.is_dir() or any(args.out.iterdir())):
        parser.error("--out должен указывать на новую или пустую папку прогона")
    try:
        run(args)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Прогон остановлен. {error}\n")


if __name__ == "__main__":
    main()
