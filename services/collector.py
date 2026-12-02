"""Collector: subscribes to the broker, rebuilds each device's message stream and writes one
17-feature window per device per simulated minute into `feature_windows`.

Inputs
  campus/<type>/<id>[/...]      raw telemetry  -> observed message count / topics (cross-check)
  campus/<type>/<id>/digest     edge digest    -> sensor_mean, sensor_std
  gateway/flows/<id>            flow record    -> communication features
  gateway/tick                  end of minute k -> window k-1 is finalised (one-tick grace period)

    python -m services.collector
"""
import json
import logging
import queue
import threading
from collections import defaultdict
from datetime import datetime, timezone

from sqlalchemy import insert

from dna.db.models import FeatureWindow
from dna.db.session import session_scope
from dna.features import RAW_FEATURES
from services.mqtt_util import make_client

log = logging.getLogger("collector")
FLOW = ["msg_rate", "payload_mean", "payload_std", "iat_mean", "iat_std", "bytes_out", "bytes_in",
        "uniq_dst_ip", "uniq_dst_port", "syn_count", "failed_conn", "topic_count"]


class Collector:
    def __init__(self):
        self.buf = defaultdict(lambda: defaultdict(lambda: {"msgs": 0, "topics": set()}))  # k -> dev -> window
        self.last_sensor = {}
        self.lock = threading.Lock()
        self.out = queue.Queue()
        self.stats = {"windows": 0, "messages": 0}

    def on_message(self, client, userdata, msg):
        topic = msg.topic
        try:
            if topic.startswith("campus/"):
                parts = topic.split("/")
                dev = parts[2]
                data = json.loads(msg.payload)
                k = int(data["k"])
                with self.lock:
                    w = self.buf[k][dev]
                    if topic.endswith("/digest"):
                        w["sensor_mean"], w["sensor_std"] = data["sensor_mean"], data["sensor_std"]
                    else:
                        w["msgs"] += 1
                        w["topics"].add(topic)
                        self.stats["messages"] += 1
            elif topic.startswith("gateway/flows/"):
                data = json.loads(msg.payload)
                with self.lock:
                    w = self.buf[int(data["k"])][data["id"]]
                    w.update({f: float(data[f]) for f in FLOW})
                    w.update(t=int(data["t"]), truth=data.get("truth", "benign"))
            elif topic == "gateway/tick":
                self.finalise(int(json.loads(msg.payload)["k"]) - 1)
        except Exception as e:
            log.error("bad message on %s: %s", topic, e)

    def finalise(self, k):
        with self.lock:
            stale = [kk for kk in self.buf if kk <= k]
            windows = {kk: self.buf.pop(kk) for kk in stale}
        now = datetime.now(timezone.utc)
        rows = []
        for kk in sorted(windows):
            for dev, w in windows[kk].items():
                if "msg_rate" not in w:            # no flow record -> device unseen this minute
                    continue
                if "sensor_mean" not in w:         # digest lost: carry the last known value forward
                    w["sensor_mean"], w["sensor_std"] = self.last_sensor.get(dev, (0.0, 0.0))
                self.last_sensor[dev] = (w["sensor_mean"], w["sensor_std"])
                row = {f: w[f] for f in FLOW}
                row.update(sensor_mean=float(w["sensor_mean"]), sensor_std=float(w["sensor_std"]))
                row["out_in_ratio"] = float(add_ratio_scalar(row["bytes_out"], row["bytes_in"]))
                rows.append(dict(row, device_id=dev, ts=now, sim_t=w["t"], hour=(w["t"] % 1440) / 60,
                                 observed_msgs=w["msgs"], truth_label=w["truth"]))
        if rows:
            self.out.put(rows)

    def writer(self):
        while True:
            rows = self.out.get()
            try:
                with session_scope() as s:
                    s.execute(insert(FeatureWindow), rows)
                self.stats["windows"] += len(rows)
                if self.stats["windows"] % (24 * 30) < len(rows):
                    log.info("windows written: %d   telemetry messages seen: %d",
                             self.stats["windows"], self.stats["messages"])
            except Exception as e:
                log.error("DB write failed (%d rows dropped): %s", len(rows), e)


def add_ratio_scalar(bytes_out, bytes_in):
    import math
    return math.log((bytes_out + 1) / (bytes_in + 1))


assert set(FLOW) | {"sensor_mean", "sensor_std", "out_in_ratio"} == set(RAW_FEATURES)


def main():
    col = Collector()
    threading.Thread(target=col.writer, daemon=True).start()
    make_client("collector", on_message=col.on_message, subscribe=("campus/#", "gateway/#"))
    log.info("Collector subscribed to campus/# and gateway/#")
    threading.Event().wait()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [collector] %(message)s")
    try:
        main()
    except KeyboardInterrupt:
        pass
