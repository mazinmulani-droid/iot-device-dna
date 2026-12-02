"""Background MQTT link for the API: keeps the latest simulator status and sends control commands."""
import json
import threading
import time

from dna import config
from services.broker import broker_running
from services.mqtt_util import make_client, publish_json


class LiveLink:
    def __init__(self):
        self.status = {}
        self.received_at = 0.0
        self.client = None
        self.lock = threading.Lock()

    def start(self):
        threading.Thread(target=self._connect, daemon=True).start()

    def _connect(self):
        while self.client is None:
            if broker_running():
                try:
                    self.client = make_client(f"api-{int(time.time())}", on_message=self._on_message,
                                              subscribe=("sim/status",), retries=3)
                    return
                except OSError:
                    pass
            time.sleep(2)

    def _on_message(self, client, userdata, msg):
        with self.lock:
            self.status = json.loads(msg.payload)
            self.received_at = time.time()

    def snapshot(self) -> dict:
        with self.lock:
            s = dict(self.status)
            age = time.time() - self.received_at if self.received_at else None
        s["status_age_s"] = round(age, 1) if age is not None else None
        s["simulator_online"] = age is not None and age < max(10, 4 * config.SECONDS_PER_WINDOW)
        return s

    def send(self, topic: str, payload: dict) -> bool:
        if self.client is None:
            return False
        info = publish_json(self.client, topic, payload, qos=1)
        info.wait_for_publish(3)
        return info.is_published()


link = LiveLink()
