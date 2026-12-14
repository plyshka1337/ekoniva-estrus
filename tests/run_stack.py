"""Run the full suite in a disposable Compose project with its own ports and data."""

import os
from pathlib import Path
import secrets
import subprocess


ROOT = Path(__file__).resolve().parents[1]


def main():
    project = "ekoniva-check-" + secrets.token_hex(8)
    compose = [
        "docker", "compose", "--env-file", ".env.example", "-p", project,
        "-f", "compose.yaml", "-f", "compose.demo.yaml", "-f", "compose.1c.yaml",
    ]
    credentials = (
        "POSTGRES_PASSWORD", "MQTT_SENSOR_PASSWORD", "MQTT_DETECTOR_PASSWORD",
        "STREAM_SENSOR_PASSWORD", "STREAM_WORKER_PASSWORD", "STREAM_READER_PASSWORD",
        "API_TECHNICIAN_PASSWORD", "API_ZOOTECHNICIAN_PASSWORD", "API_MANAGER_PASSWORD",
        "API_ADMIN_PASSWORD", "ONEC_SERVICE_TOKEN",
    )
    env = {**os.environ, **{key: secrets.token_hex(24) for key in credentials},
           "MQTT_PORT": "0", "POSTGRES_PORT": "0", "API_PORT": "0",
           "POSTGRES_USER": "ekoniva", "POSTGRES_DB": "ekoniva"}
    # Use the same default topics in the broker and in the test clients.
    for key in list(env):
        if key.startswith(("MQTT_", "STREAM_")) and key.endswith("_TOPIC"):
            del env[key]

    def run(*args):
        subprocess.run([*compose, *args], cwd=ROOT, env=env, check=True)

    print(f"Test project: {project}", flush=True)
    try:
        run("up", "-d", "--build", "--wait", "--wait-timeout", "180")
        flags = ["-e", "API_TEST_URL=http://api:8000", "-e", "MQTT_HOST=mosquitto",
                 "-e", "MQTT_PORT=1883"]
        for key in credentials:
            if key.startswith(("STREAM_", "MQTT_")):
                flags.extend(["-e", key])
        for group in ("DB", "MQTT", "STREAM", "API", "ONEC"):
            flags.extend(["-e", f"RUN_{group}_TESTS=1"])
        run("run", "--rm", "--no-deps", "-T", *flags,
            "-v", "./tests:/app/tests:ro", "-v", "./db:/app/db:ro",
            "api", "python", "-m", "unittest", "discover", "-s", "tests", "-v")
    finally:
        run("down", "--volumes")


if __name__ == "__main__":
    main()
