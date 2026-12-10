"""Адаптер открытого CSV примера ScanME. Исходная зона времени в примере не указана."""

import argparse
import csv
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from .detector import HISTORY, MEASUREMENT_FIELDS, STEP
from .evaluate import iso, write


def prepare(source, destination):
    if source.resolve() == destination.resolve():
        raise ValueError("Укажите отдельный выходной файл")
    with source.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if set(reader.fieldnames or ()) != {"ID", "DateTime", "Rumination", "Activity"}:
            raise ValueError("Ожидается исходный CSV ScanME с ID, DateTime, Rumination, Activity")
        rows = list(reader)
    if not rows or any(not row.get("ID") for row in rows):
        raise ValueError("Отсутствуют строки или идентификаторы животных")

    identities = {cow: f"SCANME-{i:02}" for i, cow in enumerate(sorted({row["ID"] for row in rows}), start=1)}
    measurements, timestamps = [], []
    invalid_packets = 0
    for line, row in enumerate(rows, start=2):
        try:
            ts = datetime.fromisoformat(row["DateTime"])
            if ts.utcoffset() is not None or ts.hour % 2 or ts.minute or ts.second or ts.microsecond:
                raise ValueError("Ожидается исходная двухчасовая отметка без зоны")
            ts = ts.replace(tzinfo=timezone.utc)
            activity = float(row["Activity"])
            rumination = float(row["Rumination"])
        except (ValueError, TypeError) as error:
            raise ValueError(f"Не удалось прочитать строку ScanME {line}") from error

        activity = activity if math.isfinite(activity) and activity >= 0 else None
        rumination = rumination if 0 <= rumination <= 120 else None
        valid = activity is not None and rumination is not None
        invalid_packets += int(not valid)
        timestamps.append(ts)
        measurements.append(dict(
            cow_id=identities[row["ID"]], ts=iso(ts), activity=activity, rumination=rumination,
            quality_flag="ok" if valid else "out_of_range",
        ))

    first, end = min(timestamps), max(timestamps)
    start = first + HISTORY - STEP
    if end <= start:
        raise ValueError("После семи суток прогрева требуется хотя бы один шаг наблюдения")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as staging:
        pending = Path(staging) / "measurements.csv"
        write(pending, MEASUREMENT_FIELDS, measurements)
        pending.replace(destination)
    return {
        "rows": len(measurements), "cows": len(identities), "out_of_range": invalid_packets,
        "start": iso(start), "end": iso(end), "clock": "source wall time on a UTC-shaped model grid",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        stats = prepare(args.source, args.out)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Подготовка остановлена. {error}\n")
    print(json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    main()
