#!/bin/sh
set -eu

: "${MQTT_SENSOR_PASSWORD:?Missing sensor password}"
: "${MQTT_DETECTOR_PASSWORD:?Missing detector password}"

mkdir -p /tmp/ekoniva-mqtt
chmod 700 /tmp/ekoniva-mqtt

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

chmod 600 /tmp/ekoniva-mqtt/passwords /tmp/ekoniva-mqtt/acl
chown -R mosquitto:mosquitto /tmp/ekoniva-mqtt

exec mosquitto -c /mosquitto/config/mosquitto.conf