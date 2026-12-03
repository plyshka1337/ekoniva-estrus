"""Детектор на двухчасовой сетке с независимым состоянием каждой коровы."""

import math
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from statistics import mean
from typing import Optional

from .evaluate import H, dt, iso
from .windows import rank_windows, recommendation

MEASUREMENT_FIELDS = ("cow_id", "ts", "activity", "rumination", "quality_flag")
STATUS_FIELDS = ["cow_id", "ts", "status", "baseline_activity", "baseline_rumination", "alert"]
STEP = 2 * H
HISTORY = timedelta(days=7)
MIN_VALID = 60
NO_DATA_AFTER = 12 * H


@dataclass(frozen=True)
class Measurement:
    cow_id: str
    ts: datetime
    activity: Optional[float]
    rumination: Optional[float]
    quality_flag: str

    @classmethod
    def from_message(cls, payload):
        if not isinstance(payload, dict) or set(payload) != set(MEASUREMENT_FIELDS):
            raise ValueError("Ожидаются пять полей пакета измерений")
        cow_id, ts, activity, rumination, flag = (payload[key] for key in MEASUREMENT_FIELDS)
        if not isinstance(cow_id, str) or not cow_id.strip() or not isinstance(ts, str):
            raise ValueError("cow_id и ts должны быть непустыми строками")
        if not isinstance(flag, str):
            raise ValueError("quality_flag должен быть строкой")
        for value in (activity, rumination):
            if value is not None and type(value) not in (int, float):
                raise ValueError("Значения измерения должны быть числами или null")
        try:
            activity = float(activity) if activity is not None else None
            rumination = float(rumination) if rumination is not None else None
        except OverflowError as error:
            raise ValueError("Значение измерения вне диапазона float") from error
        return cls(cow_id, dt(ts), activity, rumination, flag)

    def as_message(self):
        return dict(
            cow_id=self.cow_id, ts=iso(self.ts), activity=self.activity,
            rumination=self.rumination, quality_flag=self.quality_flag,
        )

    @property
    def valid(self):
        return (
            self.quality_flag.strip().lower() == "ok"
            and self.activity is not None and math.isfinite(self.activity) and self.activity >= 0
            and self.rumination is not None and 0 <= self.rumination <= 120
        )


@dataclass(frozen=True)
class Alert:
    cow_id: str
    alert_ts: datetime
    estrus_start_est: Optional[datetime]
    window_start: datetime = field(init=False)
    window_end: datetime = field(init=False)

    def __post_init__(self):
        lo, hi = recommendation(self.alert_ts, self.estrus_start_est)
        object.__setattr__(self, "window_start", lo)
        object.__setattr__(self, "window_end", hi)

    @property
    def window_source(self):
        return "estimated_start" if self.estrus_start_est is not None else "fallback_no_start"

    def window_status(self, now):
        if now > self.window_end:
            return "expired"
        return "open" if now >= self.window_start else "upcoming"

    def as_message(self):
        return dict(
            cow_id=self.cow_id, alert_ts=iso(self.alert_ts),
            estrus_start_est=iso(self.estrus_start_est) if self.estrus_start_est is not None else None,
            window_start=iso(self.window_start), window_end=iso(self.window_end),
        )


@dataclass
class Observation:
    cow_id: str
    ts: datetime
    status: str
    baseline_activity: Optional[float]
    baseline_rumination: Optional[float]
    alert: Optional[Alert]
    latest_alert: Optional[Alert]

    def as_csv_row(self):
        baseline_a = self.baseline_activity
        baseline_r = self.baseline_rumination
        return dict(
            cow_id=self.cow_id, ts=iso(self.ts), status=self.status,
            baseline_activity=round(baseline_a, 4) if baseline_a is not None else None,
            baseline_rumination=round(baseline_r, 4) if baseline_r is not None else None,
            alert=int(self.alert is not None),
            window_status=self.latest_alert.window_status(self.ts) if self.latest_alert else None,
            window_source=self.latest_alert.window_source if self.latest_alert else None,
        )


@dataclass
class CowState:
    history: deque = field(default_factory=deque)
    packets: dict = field(default_factory=dict)
    last_valid: Optional[datetime] = None
    active: bool = False
    recovery: int = 0
    latest_alert: Optional[Alert] = None

    def observe(self, cow_id, ts, warming_up):
        oldest = ts - HISTORY
        self.packets.pop(oldest - STEP, None)
        while self.history and self.history[0].ts < oldest:
            self.history.popleft()

        a0 = r0 = None
        if not warming_up and len(self.history) >= MIN_VALID:
            a0 = mean(packet.activity for packet in self.history)
            r0 = mean(packet.rumination for packet in self.history)

        packet = self.packets.get(ts)
        alert = None
        if packet is None or not packet.valid:
            status = "missing"
            self.recovery = 0
            if self.last_valid is None or ts - self.last_valid > NO_DATA_AFTER:
                status = "no_data"
                self.active = False
        else:
            self.last_valid = ts
            if a0 is None or r0 is None or a0 <= 0 or r0 <= 0:
                status = "insufficient_history"
                self.history.append(packet)
            elif packet.activity >= 1.3 * a0 and packet.rumination <= 0.9 * r0:
                status = "estrus_signal"
                self.recovery = 0
                if not self.active:
                    alert = self.latest_alert = Alert(cow_id, ts, ts - STEP)
                self.active = True
            elif self.active:
                status = "recovery"
                self.recovery += 1
                if self.recovery == 2:
                    self.active = False
                    self.recovery = 0
            else:
                status = "normal"
                self.history.append(packet)

        return Observation(cow_id, ts, status, a0, r0, alert, self.latest_alert)


class StreamDetector:
    """Принять пакеты текущего интервала через submit, затем закрыть его через tick."""

    def __init__(self, cow_ids, start):
        if start.utcoffset() is None:
            raise ValueError("Начало экспозиции должно содержать часовой пояс")
        self.start = start
        self.now = start - HISTORY
        self.cows = {cow_id: CowState() for cow_id in cow_ids}
        if not self.cows:
            raise ValueError("Требуется хотя бы одна корова")

    def submit(self, packet: Measurement):
        state = self.cows.get(packet.cow_id)
        if state is None:
            raise ValueError(f"Неизвестная корова: {packet.cow_id}")
        previous = state.packets.get(packet.ts)
        if previous is not None:
            if previous != packet:
                raise ValueError(f"Конфликт пакетов: {packet.cow_id} {iso(packet.ts)}")
            return
        if packet.ts != self.now + STEP:
            raise ValueError(f"Ожидался пакет {iso(self.now + STEP)}, получен {iso(packet.ts)}")
        state.packets[packet.ts] = packet

    def tick(self, ts):
        if (ts - self.now) % STEP:
            raise ValueError("Метка часов вне двухчасовой сетки")
        if ts <= self.now:
            return []
        if ts != self.now + STEP:
            raise ValueError(f"Пропущен шаг часов {iso(self.now + STEP)}")
        self.now = ts
        warming_up = ts <= self.start
        observations = [state.observe(cow_id, ts, warming_up) for cow_id, state in self.cows.items()]
        return [] if warming_up else observations

    def priority(self):
        alerts = (state.latest_alert.as_message() for state in self.cows.values() if state.latest_alert)
        return rank_windows(self.cows, alerts, self.now)
