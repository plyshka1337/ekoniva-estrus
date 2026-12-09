"""Локальный MQTT-транспорт для модельных измерений, часов и алертов."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from queue import Empty, Queue
from threading import Event
from time import monotonic

import paho.mqtt.client as mqtt

from .detector import STEP, Measurement
from .evaluate import dt, iso

from dotenv import load_dotenv

import logging
from .validation import validate_measurement

from . import database

TIMEOUT = 10

logger = logging.getLogger(__name__)

@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    measurements: str
    clock: str
    alerts: str

    @classmethod
    def from_env(cls):
        load_dotenv()
        topics = (
            os.getenv("MQTT_MEASUREMENTS_TOPIC", "ekoniva/demo/measurements"),
            os.getenv("MQTT_CLOCK_TOPIC", "ekoniva/demo/clock"),
            os.getenv("MQTT_ALERTS_TOPIC", "ekoniva/demo/alerts"),
        )
        if len(set(topics)) != 3 or any(not t or "+" in t or "#" in t for t in topics):
            raise ValueError("Для измерений, часов и алертов нужны три разных MQTT-топика без масок")
        return cls(os.getenv("MQTT_HOST", "127.0.0.1"), int(os.getenv("MQTT_PORT", 1883)), *topics)


def wait_for(queue, timeout, context):
    try:
        item = queue.get(timeout=timeout)
    except Empty as error:
        raise TimeoutError(context) from error
    if isinstance(item, Exception):
        raise item
    return item


class Connection:
    def __init__(self, subscriptions):
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, reconnect_on_failure=False)
        self.ready = Queue()
        self.messages = Queue()
        self.client.on_disconnect = self.on_disconnect
        self.client.on_connect = self.on_connect
        self.client.on_subscribe = self.on_subscribe
        self.client.on_message = lambda _client, _userdata, msg: self.messages.put(msg)
        self.subscriptions = subscriptions

    def on_connect(self, client, _userdata, _flags, reason, _props):
        if reason.is_failure:
            self.ready.put(ConnectionError(f"MQTT CONNECT: {reason}"))
        elif self.subscriptions:
            code, _ = client.subscribe([(topic, 1) for topic in self.subscriptions])
            if code != mqtt.MQTT_ERR_SUCCESS:
                self.ready.put(ConnectionError(f"MQTT SUBSCRIBE: {code}"))
        else:
            self.ready.put(True)

    def on_subscribe(self, _client, _userdata, _mid, reasons, _props):
        if len(reasons) != len(self.subscriptions) or any(reason.value != 1 for reason in reasons):
            self.ready.put(ConnectionError(f"MQTT SUBACK: требуется QoS 1, получено {reasons}"))
        else:
            self.ready.put(True)

    def on_disconnect(self, _client, _userdata, _flags, reason, _props):
        error = ConnectionError(f"Соединение с MQTT закрыто ({reason})")
        self.ready.put(error)
        self.messages.put(error)

    def publish(self, topic, payload):
        message = self.client.publish(topic, json.dumps(payload, allow_nan=False), qos=1)
        message.wait_for_publish(timeout=TIMEOUT)
        if not message.is_published():
            raise TimeoutError(f"Брокер не подтвердил публикацию в {topic}")


@contextmanager
def connect(settings, subscriptions=(), *, role):
    credentials = {
        "sensor": "MQTT_SENSOR_PASSWORD",
        "detector": "MQTT_DETECTOR_PASSWORD",
    }

    if role not in credentials:
        raise ValueError("Unknown MQTT role")

    password = os.getenv(credentials[role])

    if not password:
        raise ValueError(f"Missing MQTT password for {role}")

    connection = Connection(subscriptions)
    connection.client.username_pw_set(role, password)
    connection.client.connect(settings.host, settings.port)
    connection.client.loop_start()

    try:
        wait_for(connection.ready, TIMEOUT, "MQTT connection timeout")
        yield connection
    finally:
        connection.client.disconnect()
        connection.client.loop_stop()


def publish_frames(settings, frames, speed, stop):
    delay = STEP.total_seconds() / speed if speed else 0
    with connect(settings, role="sensor") as publisher:
        started = monotonic()
        for index, (ts, packets) in enumerate(frames):
            if stop.wait(max(0, started + delay * index - monotonic())):
                return
            for packet in packets:
                publisher.publish(settings.measurements, packet.as_message())
            publisher.publish(settings.clock, {"ts": iso(ts)})


def consume(connection, settings, detector, end, record, timeout, db_conn=None):
    while detector.now < end:
        message = wait_for(
            connection.messages,
            timeout,
            "Не поступают измерения или модельные часы",
        )

        if message.topic == settings.measurements:
            try:
                measurement = validate_measurement(message.payload)

                if db_conn is not None:
                    with db_conn.transaction():
                        database.save_reading(db_conn, measurement)
                        detector.submit(measurement)
                else:
                    detector.submit(measurement)

            except ValueError as error:
                logger.warning(
                    "MQTT measurement rejected: %s", error
                )

            continue

        payload = json.loads(message.payload)

        if (
            not isinstance(payload, dict)
            or set(payload) != {"ts"}
            or not isinstance(payload["ts"], str)
        ):
            raise ValueError(
                "Модельные часы должны содержать строковое поле ts"
            )

        ts = dt(payload["ts"])

        if ts > end:
            raise ValueError(
                "Модельные часы вышли за пределы ожидаемой экспозиции"
            )

        for observation in detector.tick(ts):
            if observation.alert is not None:

                if db_conn is not None:
                    with db_conn.transaction():
                        database.save_alert(
                            db_conn, observation.alert
                        )

                connection.publish(
                    settings.alerts,
                    observation.alert.as_message(),
                )

            record(observation)

def run_demo(settings, frames, speed, detector, end, record, db_conn=None):
    stop = Event()
    topics = (settings.measurements, settings.clock)
    with connect(settings, topics, role="detector") as connection, ThreadPoolExecutor(max_workers=1) as pool:
        publisher = pool.submit(publish_frames, settings, frames, speed, stop)

        def report_failure(future):
            error = future.exception()
            if error is not None:
                connection.messages.put(error)

        publisher.add_done_callback(report_failure)
        try:
            timeout = TIMEOUT + (STEP.total_seconds() / speed if speed else 0)
            consume(
                connection,
                settings,
                detector,
                end,
                record,
                timeout,
                db_conn=db_conn,
)
            publisher.result()
        finally:
            stop.set()
