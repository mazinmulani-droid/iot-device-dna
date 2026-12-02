"""Tests run against a throw-away SQLite database, never the live PostgreSQL."""
import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="iot-dna-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.sqlite"
os.environ["DNA_LOG_DIR"] = _tmp
os.environ["MQTT_PORT"] = "18839"   # nothing listens here, so tests never touch the live broker
