"""Постоянный обработчик измерений и доставки алертов."""

import argparse
import json
import logging
import os
import signal
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import timedelta
from threading import Event, Lock
from time import monotonic

import paho.mqtt.client as mqtt
from dotenv import load_dotenv
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties
from paho.mqtt.subscribeoptions import SubscribeOptions
from psycopg import Error

from . import database, stream
from .detector import STEP
from .evaluate import iso

logger = logging.getLogger(__name__)
WORKER_LOCK = 402702
MQTT_INFLIGHT = 64


@dataclass(frozen=True)
class BrokerSettings:
    host: str
    port: int
    password: str = field(repr=False)
    client_id: str
    measurements_topic: str
    alerts_topic: str
    ca_file: str = ""

    @classmethod
    def from_env(cls):
        load_dotenv()
        settings = cls(
            host=os.getenv("STREAM_MQTT_HOST", os.getenv("MQTT_HOST", "127.0.0.1")),
            port=int(os.getenv("STREAM_MQTT_PORT", os.getenv("MQTT_PORT", "1883"))),
            password=os.getenv("STREAM_WORKER_PASSWORD", ""),
            client_id=os.getenv("STREAM_MQTT_CLIENT_ID", "ekoniva-stream-worker"),
            measurements_topic=os.getenv("STREAM_MEASUREMENTS_TOPIC", "ekoniva/live/measurements"),
            alerts_topic=os.getenv("STREAM_ALERTS_TOPIC", "ekoniva/live/alerts"),
            ca_file=os.getenv("STREAM_MQTT_CA_FILE", ""),
        )
        if not settings.password or not settings.client_id:
            raise ValueError("Нужны пароль MQTT и постоянный идентификатор обработчика")
        topics = (settings.measurements_topic, settings.alerts_topic)
        if len(set(topics)) != 2 or any(
            not topic or any(char.isspace() or char in "+#\0" for char in topic) for topic in topics
        ):
            raise ValueError("Для рабочего потока нужны два разных MQTT-топика без масок")
        return settings


class Broker:
    def __init__(self, settings, receive):
        self.settings = settings
        self.receive = receive
        self.ready = Event()
        self.error = None
        self.pubacks = OrderedDict()
        self.ack_lock = Lock()
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=settings.client_id,
            protocol=mqtt.MQTTv5,
            manual_ack=True,
        )
        self.client.username_pw_set("stream_worker", settings.password)
        if settings.ca_file:
            self.client.tls_set(ca_certs=settings.ca_file)
        self.client.reconnect_delay_set(min_delay=1, max_delay=30)
        self.client.max_queued_messages_set(MQTT_INFLIGHT)
        self.client.on_connect = self.on_connect
        self.client.on_subscribe = self.on_subscribe
        self.client.on_disconnect = self.on_disconnect
        self.client.on_message = self.on_message
        self.client.on_publish = self.on_publish

    def __enter__(self):
        properties = Properties(PacketTypes.CONNECT)
        properties.SessionExpiryInterval = 86400
        properties.ReceiveMaximum = MQTT_INFLIGHT
        self.client.connect_async(
            self.settings.host, self.settings.port, keepalive=30,
            clean_start=False, properties=properties,
        )
        self.client.loop_start()
        return self

    def __exit__(self, *exc_info):
        self.client.disconnect()
        self.client.loop_stop()

    def on_connect(self, client, _userdata, _flags, reason, _props):
        if reason.is_failure:
            logger.warning("Подключение обработчика к MQTT отклонено (%s)", reason)
            return
        code, _ = client.subscribe(
            self.settings.measurements_topic,
            options=SubscribeOptions(qos=1, retainAsPublished=True, retainHandling=2),
        )
        if code != mqtt.MQTT_ERR_SUCCESS:
            self.error = ConnectionError(f"Ошибка подписки MQTT ({code})")

    def on_subscribe(self, _client, _userdata, _mid, reasons, _props):
        if len(reasons) == 1 and reasons[0].value == 1:
            self.ready.set()
        else:
            self.error = ConnectionError(f"Для измерений требуется подписка с QoS 1 ({reasons})")

    def on_disconnect(self, _client, _userdata, _flags, reason, _props):
        self.ready.clear()
        if reason.is_failure:
            logger.warning("Связь обработчика с MQTT прервана (%s)", reason)

    def on_message(self, client, _userdata, message):
        if self.error is not None:
            return
        try:
            self.receive(message)
            if message.qos and client.ack(message.mid, message.qos) != mqtt.MQTT_ERR_SUCCESS:
                logger.warning("Не удалось подтвердить обработанное измерение MQTT")
        except Exception as error:
            self.error = error
            client.disconnect()

    def on_publish(self, _client, _userdata, mid, reason, _props):
        with self.ack_lock:
            self.pubacks[mid] = reason
            if len(self.pubacks) > MQTT_INFLIGHT:
                self.pubacks.popitem(last=False)

    def publish(self, alert):
        message = self.client.publish(self.settings.alerts_topic, json.dumps(alert), qos=1)
        if message.rc != mqtt.MQTT_ERR_SUCCESS:
            raise ConnectionError(f"Публикация MQTT отклонена клиентом ({message.rc})")
        message.wait_for_publish(timeout=4)
        if not message.is_published():
            raise TimeoutError("Брокер не подтвердил алерт")
        with self.ack_lock:
            reason = self.pubacks.pop(message.mid, None)
        if reason is None or reason.is_failure:
            raise ConnectionError(f"Публикация алерта отклонена брокером ({reason})")


def deliver_alert(conn, broker):
    alert = stream.next_alert(conn)
    if alert is None:
        return False
    try:
        broker.publish(alert)
    except (OSError, RuntimeError, ValueError) as error:
        logger.warning("Запланирован повтор публикации %s %s (%s)",
                       alert["cow_id"], alert["alert_ts"], error)
        stream.record_delivery(conn, alert, published=False)
        return False
    else:
        stream.record_delivery(conn, alert, published=True)
        return True


def serve(settings, grace_seconds, stop, *,
          clock=stream.utc_now, connect=database.connect, poll_seconds=1):
    with connect() as conn, connect() as ingest_conn:
        for session in (conn, ingest_conn):
            session.autocommit = True
            session.execute("SET statement_timeout = '10s'")
            session.execute("SET lock_timeout = '5s'")
        if not conn.execute("SELECT pg_try_advisory_lock(%s)", (WORKER_LOCK,)).fetchone()[0]:
            raise RuntimeError("Для этой базы уже работает обработчик")
        through = stream.initialize(conn, clock(), grace_seconds)
        next_close = through + STEP + timedelta(seconds=grace_seconds)
        stream.heartbeat(conn, False)

        def receive(message):
            stream.ingest(ingest_conn, message.payload, clock(), qos=message.qos, retained=message.retain)

        with Broker(settings, receive) as broker:
            logger.info("Обработчик запущен, последний закрытый интервал %s", iso(through))
            next_heartbeat = 0
            last_connected = None
            try:
                while not stop.is_set():
                    if broker.error is not None:
                        raise RuntimeError("Обработка MQTT остановлена") from broker.error
                    connected = broker.ready.is_set()
                    if connected != last_connected or monotonic() >= next_heartbeat:
                        stream.heartbeat(conn, connected)
                        last_connected = connected
                        next_heartbeat = monotonic() + 5
                    now = clock()
                    if now >= next_close and stream.close_interval(conn, now):
                        next_close += STEP
                        continue
                    if connected and deliver_alert(conn, broker):
                        continue
                    stop.wait(poll_seconds)
            finally:
                try:
                    stream.heartbeat(conn, False)
                except Error:
                    logger.warning("Не удалось обновить состояние обработчика при остановке")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="Запустить постоянный обработчик")
    commands.add_parser("health", help="Проверить готовность обработчика")
    register = commands.add_parser("register", help="Зарегистрировать коров рабочего потока")
    register.add_argument("cow_id", nargs="+")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    try:
        if args.command == "register":
            with database.connect() as conn:
                stream.register_cows(conn, args.cow_id)
        elif args.command == "health":
            with database.connect() as conn:
                status = stream.health(conn, stream.utc_now())
            print(json.dumps(status, default=iso))
            return 0 if status["ready"] else 1
        else:
            stop = Event()
            signal.signal(signal.SIGINT, lambda _signum, _frame: stop.set())
            signal.signal(signal.SIGTERM, lambda _signum, _frame: stop.set())
            serve(BrokerSettings.from_env(), int(os.getenv("STREAM_GRACE_SECONDS", "120")), stop)
    except (Error, OSError, ValueError, RuntimeError) as error:
        logger.error("%s", error, exc_info=args.command == "run")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
