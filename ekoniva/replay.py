"""Подготовка исторических измерений для детектора и MQTT-прогона."""

import csv
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from statistics import mean, median

from .detector import HISTORY, MEASUREMENT_FIELDS, MIN_VALID, STEP, Measurement
from .evaluate import H, evaluate, iso, write
from .validation import validate_packet


@dataclass
class Replay:
    start: datetime
    end: datetime
    cow_ids: list[str]
    packets: dict[datetime, dict[str, Measurement]]

    def frames(self):
        ts = self.start - HISTORY + STEP
        while ts <= self.end:
            yield ts, self.packets.get(ts, {}).values()
            ts += STEP


def fit_daily_profile(replay, end_of_calibration):
    """Медианы по времени суток из раннего отрезка и ошибки на позднем."""
    if not replay.start < end_of_calibration < replay.end:
        raise ValueError("Граница калибровки должна лежать внутри периода наблюдения")
    history = defaultdict(lambda: defaultdict(list))
    holdout = defaultdict(list)
    for ts, packets in replay.frames():
        for packet in packets:
            if packet.valid:
                if ts <= end_of_calibration:
                    history[packet.cow_id][ts.hour].append(packet)
                else:
                    holdout[packet.cow_id].append(packet)

    fields = ("activity", "rumination")
    cows = {}
    for cow_id, hours in history.items():
        levels = {
            hour: {field: median(getattr(row, field) for row in samples) for field in fields}
            for hour, samples in sorted(hours.items()) if len(samples) >= 7
        }
        checked = [row for row in holdout[cow_id] if row.ts.hour in levels]
        if not checked:
            continue
        samples = [row for batch in hours.values() for row in batch]
        constant = {field: median(getattr(row, field) for row in samples) for field in fields}
        cows[cow_id] = {
            "hours": levels,
            "fit_packets": len(samples),
            "holdout_packets": len(checked),
            "mae": {
                field: {
                    "daily": round(mean(abs(getattr(row, field) - levels[row.ts.hour][field]) for row in checked), 3),
                    "constant": round(mean(abs(getattr(row, field) - constant[field]) for row in checked), 3),
                }
                for field in fields
            },
        }
    if not cows:
        raise ValueError("Мало валидных пакетов для калибровки и отложенной проверки")
    return {"fit_through": iso(end_of_calibration), "cows": cows}


def prepare_replay(measurements, start, end, truth, source, out, *, calibration_end=None):
    if start >= end or any(at.hour % 2 or at.minute or at.second or at.microsecond for at in (start, end)):
        raise ValueError("Границы наблюдения должны быть возрастающими и лежать на двухчасовой сетке UTC")

    first = start - HISTORY + STEP
    packets = defaultdict(dict)
    cow_ids = set()
    duplicates = 0
    with measurements.open(encoding="utf-8-sig", newline="") as file:
        rows = csv.DictReader(file)
        if len(rows.fieldnames or ()) != len(MEASUREMENT_FIELDS) or set(rows.fieldnames) != set(MEASUREMENT_FIELDS):
            raise ValueError("Заголовок CSV должен содержать cow_id, ts, activity, rumination, quality_flag")
        for line, row in enumerate(rows, start=2):
            try:
                if None in row or None in row.values():
                    raise ValueError("Неверное количество полей")
                for field in ("activity", "rumination"):
                    value = row[field].strip()
                    row[field] = float(value) if value else None
                packet = validate_packet(Measurement.from_message(row))
                if not first <= packet.ts <= end or (packet.ts - first) % STEP:
                    raise ValueError("Метка вне заданного интервала или двухчасовой сетки")
                if packet.quality_flag.strip().lower() == "ok" and not packet.valid:
                    raise ValueError("Флаг ok требует обоих действительных измерений")
                previous = packets[packet.ts].get(packet.cow_id)
                if previous is not None:
                    if previous != packet:
                        raise ValueError("Разные измерения для одного ключа коровы и времени")
                    duplicates += 1
                else:
                    packets[packet.ts][packet.cow_id] = packet
                    cow_ids.add(packet.cow_id)
            except ValueError as error:
                raise ValueError(f"Измерения, строка {line}. {error}") from error

    if not any(ts > start for ts in packets):
        raise ValueError("В периоде наблюдения нет измерений")

    replay = Replay(start, end, sorted(cow_ids), packets)
    calibration = fit_daily_profile(replay, calibration_end) if calibration_end is not None else None
    spans = [dict(cow_id=cow_id, start=iso(start), end=iso(end)) for cow_id in replay.cow_ids]
    truth_rows = None
    truth_columns = None
    if truth is not None:
        with truth.open(encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file)
            truth_columns = reader.fieldnames or []
            if not {"cow_id", "estrus_start_true", "estrus_end_true"} <= set(truth_columns):
                raise ValueError("В разметке нужны cow_id, estrus_start_true и estrus_end_true")
            truth_rows = list(reader)
        if any(None in row or None in row.values() for row in truth_rows):
            raise ValueError("Неверное количество полей в строке разметки")
        try:
            evaluate(truth_rows, [], spans)
        except KeyError as error:
            raise ValueError("Разметка содержит неизвестную корову или неполный заголовок") from error

    out.mkdir(parents=True, exist_ok=True)
    write(out / "exposure.csv", ["cow_id", "start", "end"], spans)
    write(out / "measurements.csv", MEASUREMENT_FIELDS, (
        packets[ts][cow_id].as_message() for ts in sorted(packets) for cow_id in sorted(packets[ts])
    ))
    if truth_rows is not None:
        write(out / "truth.csv", truth_columns, truth_rows)
    warm_history = defaultdict(int)
    for ts, frame in packets.items():
        if ts <= start:
            for packet in frame.values():
                warm_history[packet.cow_id] += int(packet.valid)
    metadata = {
        "scenario": "external_replay",
        "source": source,
        "evaluation": "labeled" if truth is not None else "unlabeled",
        "step_hours": STEP // H,
        "history_days": HISTORY.days,
        "packets": sum(map(len, packets.values())),
        "duplicate_rows": duplicates,
        "cows_with_warmup": sum(warm_history[cow] >= MIN_VALID for cow in replay.cow_ids),
    }
    if calibration is not None:
        metadata["daily_profile"] = calibration
    (out / "scenario.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return replay
