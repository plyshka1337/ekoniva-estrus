#!/bin/sh
set -eu

: "${MQTT_SENSOR_PASSWORD:?Missing sensor password}"
: "${MQTT_DETECTOR_PASSWORD:?Missing detector password}"

validate_topics() {
    topic_list=""
    for topic in "$@"; do
        case "$topic" in
            ""|*[[:space:]+#]*) printf '%s\n' "Invalid MQTT topic" >&2; exit 1 ;;
        esac
        case " $topic_list " in
            *" $topic "*) printf '%s\n' "Duplicate MQTT topic" >&2; exit 1 ;;
        esac
        topic_list="$topic_list $topic"
    done
}

validate_topics "$MQTT_MEASUREMENTS_TOPIC" "$MQTT_CLOCK_TOPIC" "$MQTT_ALERTS_TOPIC" \
    "$STREAM_MEASUREMENTS_TOPIC" "$STREAM_ALERTS_TOPIC" "ekoniva/health"

mkdir -p /tmp/ekoniva-mqtt
chmod 700 /tmp/ekoniva-mqtt

rm -f /tmp/ekoniva-mqtt/passwords
mosquitto_passwd -b -c /tmp/ekoniva-mqtt/passwords sensor "$MQTT_SENSOR_PASSWORD"
mosquitto_passwd -b /tmp/ekoniva-mqtt/passwords detector "$MQTT_DETECTOR_PASSWORD"

cat > /tmp/ekoniva-mqtt/acl <<EOF
user sensor
topic write $MQTT_MEASUREMENTS_TOPIC
topic write $MQTT_CLOCK_TOPIC

user detector
topic read $MQTT_MEASUREMENTS_TOPIC
topic read $MQTT_CLOCK_TOPIC
topic write $MQTT_ALERTS_TOPIC
topic write ekoniva/health
EOF

if [ -n "${STREAM_SENSOR_PASSWORD}${STREAM_WORKER_PASSWORD}${STREAM_READER_PASSWORD}" ]; then
    : "${STREAM_SENSOR_PASSWORD:?Missing stream sensor password}"
    : "${STREAM_WORKER_PASSWORD:?Missing stream worker password}"
    mosquitto_passwd -b /tmp/ekoniva-mqtt/passwords stream_sensor "$STREAM_SENSOR_PASSWORD"
    mosquitto_passwd -b /tmp/ekoniva-mqtt/passwords stream_worker "$STREAM_WORKER_PASSWORD"

    cat >> /tmp/ekoniva-mqtt/acl <<EOF

user stream_sensor
topic write $STREAM_MEASUREMENTS_TOPIC

user stream_worker
topic read $STREAM_MEASUREMENTS_TOPIC
topic write $STREAM_ALERTS_TOPIC
EOF

    if [ -n "$STREAM_READER_PASSWORD" ]; then
        mosquitto_passwd -b /tmp/ekoniva-mqtt/passwords stream_reader "$STREAM_READER_PASSWORD"
        cat >> /tmp/ekoniva-mqtt/acl <<EOF

user stream_reader
topic read $STREAM_ALERTS_TOPIC
EOF
    fi
fi

chmod 600 /tmp/ekoniva-mqtt/passwords /tmp/ekoniva-mqtt/acl
chown -R mosquitto:mosquitto /tmp/ekoniva-mqtt
chown mosquitto:mosquitto /mosquitto/data

exec mosquitto -c /mosquitto/config/mosquitto.conf
