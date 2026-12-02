"""Live smart-campus fleet: 24 MQTT device clients + a gateway flow meter.

Every simulated minute (SECONDS_PER_WINDOW real seconds) each device
  * publishes its telemetry readings on  campus/<type>/<device_id>[/<sub-topic>]   (QoS 1),
    one MQTT message per reading, padded to the device's payload size;
  * publishes an edge digest of its sensor values on  campus/<type>/<device_id>/digest.
The gateway flow meter (a simulated network tap at the campus gateway, which sees the
TCP/IP traffic that MQTT alone does not expose) publishes one flow record per device on
gateway/flows/<device_id>, then a gateway/tick marker for the minute.

Behaviour comes from the same generator the models were trained on (benign test days 8-10,
looped). Attacks are injected live from MQTT commands on control/attack.

    python -m services.device_sim
"""
import json
import logging
import threading
import time

import numpy as np

from dna import config
from dna.simulation import sim
from services.mqtt_util import make_client, publish_json

log = logging.getLogger("device_sim")

LOOP_START, LOOP_END = sim.DAYS_TRAIN * sim.MIN_PER_DAY, (sim.DAYS_TRAIN + sim.DAYS_TEST) * sim.MIN_PER_DAY
LOOP_LEN = LOOP_END - LOOP_START
FLOW_FIELDS = ["msg_rate", "payload_mean", "payload_std", "iat_mean", "iat_std", "bytes_out", "bytes_in",
               "uniq_dst_ip", "uniq_dst_port", "syn_count", "failed_conn", "topic_count"]
ALL_FIELDS = FLOW_FIELDS + ["sensor_mean", "sensor_std"]
MAX_PUBLISH_PER_WINDOW = 400
SENSOR_KEY = {"TempHumidity": "temp_c", "SmartPlug": "power_w", "IPCamera": "motion", "SmartLock": "battery_pct",
              "SmartBulb": "brightness_pct", "MotionSensor": "events"}


def data_t(k: int) -> int:
    """Absolute tick k -> minute index in the looped benign trace."""
    return LOOP_START + (k - LOOP_START) % LOOP_LEN


class Fleet:
    def __init__(self):
        t0 = time.time()
        sim.RNG = np.random.default_rng(42)
        self.devices = []
        self.data = {}
        for tname, p in sim.TYPES.items():
            for i in range(sim.N_PER_TYPE):
                dev = f"{sim.PREFIX[tname]}-{i + 1:02d}"
                self.devices.append((dev, tname))
                d = sim.simulate_device(dev, tname, p)
                d = d[d.t >= LOOP_START]
                self.data[dev] = {f: d[f].to_numpy().copy() for f in ALL_FIELDS}
        self.types = dict(self.devices)
        self.overrides = {}          # (device, k) -> {field: value, "label": kind}
        self.attacks = []            # active/scheduled attack descriptors
        self.lock = threading.Lock()
        self.rng = np.random.default_rng(7)
        log.info("Loaded clean trace for %d devices (%.1f s)", len(self.devices), time.time() - t0)

    def row(self, dev: str, k: int) -> dict:
        i = data_t(k) - LOOP_START
        r = {f: float(self.data[dev][f][i]) for f in ALL_FIELDS}
        r["label"] = "benign"
        with self.lock:
            ov = self.overrides.get((dev, k))
        if ov:
            r.update(ov)
        return r

    def schedule_attack(self, dev: str, kind: str, minutes: int, k_now: int, spoof_src: str | None = None):
        import pandas as pd
        if dev not in self.types:
            raise ValueError(f"unknown device {dev}")
        if kind not in sim.ATTACK_KINDS:
            raise ValueError(f"unknown attack {kind}")
        if kind == "Device spoofing" and not spoof_src:
            # a rogue node with the behaviour of a different class claims this identity
            spoof_src = next(d for d, t in self.devices if t != self.types[dev] and t == "SmartPlug") \
                if self.types[dev] != "SmartPlug" else "TH-01"
        start = k_now + 1
        ks = np.arange(start, start + minutes)
        rows = []
        for d in {dev, spoof_src} - {None}:
            for k in ks:
                r = self.row(d, int(k))
                r.update(device_id=d, t=int(k))
                rows.append(r)
        small = pd.DataFrame(rows)
        sim.inject(small, dev, start, minutes, kind, spoof_src)
        part = small[small.device_id == dev]
        with self.lock:
            for _, r in part.iterrows():
                self.overrides[(dev, int(r.t))] = {f: float(r[f]) for f in ALL_FIELDS} | {"label": kind}
            self.attacks.append({"device_id": dev, "kind": kind, "start_k": int(start), "end_k": int(start + minutes),
                                 "spoof_src": spoof_src})
        log.warning("ATTACK scheduled: %s on %s for %d min (from tick %d)", kind, dev, minutes, start)

    def stop_attacks(self, dev: str | None, k_now: int):
        with self.lock:
            for key in [key for key in self.overrides if (dev is None or key[0] == dev) and key[1] > k_now]:
                del self.overrides[key]
            for a in self.attacks:
                if (dev is None or a["device_id"] == dev) and a["end_k"] > k_now:
                    a["end_k"] = k_now + 1
        log.warning("Attacks stopped on %s", dev or "all devices")

    def active_attacks(self, k: int):
        with self.lock:
            self.attacks = [a for a in self.attacks if a["end_k"] > k - 30]   # keep recent history briefly
            return [dict(a, active=a["start_k"] <= k < a["end_k"], remaining=max(0, a["end_k"] - k))
                    for a in self.attacks if a["end_k"] > k]


def payload_sizes(n, mean, std, rng):
    if n <= 0:
        return []
    if n == 1 or std <= 0:
        return [int(round(mean))] * n
    z = rng.standard_normal(n)
    z = (z - z.mean()) / (z.std() + 1e-9)
    return [int(max(24, round(mean + std * v))) for v in z]


def build_message(dev, tname, k, seq, value, size):
    body = {"id": dev, "k": k, "seq": seq, SENSOR_KEY[tname]: round(value, 3)}
    raw = json.dumps(body, separators=(",", ":"))
    pad = size - len(raw) - 8
    if pad > 0:
        body["fw"] = "x" * pad          # firmware-specific padding / metadata block
        raw = json.dumps(body, separators=(",", ":"))
    return raw


def main():
    fleet = Fleet()
    k = config.SIM_START_MINUTE
    state = {"k": k}

    def on_control(client, userdata, msg):
        try:
            cmd = json.loads(msg.payload)
            if msg.topic == "control/attack":
                fleet.schedule_attack(cmd["device_id"], cmd["kind"], int(cmd.get("minutes", 30)), state["k"],
                                      cmd.get("spoof_src"))
            elif msg.topic == "control/stop":
                fleet.stop_attacks(cmd.get("device_id"), state["k"])
        except Exception as e:  # never let a bad command kill the simulator
            log.error("bad control message on %s: %s", msg.topic, e)

    gateway = make_client("gateway-flowmeter", on_message=on_control, subscribe=("control/#",))
    clients = {dev: make_client(f"dev-{dev}") for dev, _ in fleet.devices}
    log.info("24 device clients + gateway connected to %s:%s; 1 sim-minute = %.1f s",
             config.MQTT_HOST, config.MQTT_PORT, config.SECONDS_PER_WINDOW)
    rng = np.random.default_rng(11)
    next_tick = time.monotonic()
    while True:
        state["k"] = k
        t = data_t(k)
        hour = (t % sim.MIN_PER_DAY) / 60
        for dev, tname in fleet.devices:
            r = fleet.row(dev, k)
            c = clients[dev]
            base = f"campus/{tname.lower()}/{dev}"
            n = int(min(MAX_PUBLISH_PER_WINDOW, round(r["msg_rate"])))
            n_topics = max(1, int(round(r["topic_count"])))
            sizes = payload_sizes(n, r["payload_mean"], r["payload_std"], rng)
            vals = r["sensor_mean"] + r["sensor_std"] * rng.standard_normal(n) if n else []
            for i in range(n):
                topic = base if (i % n_topics) == 0 else f"{base}/{['state', 'event', 'cfg'][(i % n_topics) % 3]}{i % n_topics}"
                c.publish(topic, build_message(dev, tname, k, i, float(vals[i]), sizes[i]), qos=config.MQTT_QOS)
            publish_json(c, f"{base}/digest", {"id": dev, "k": k, "sensor_mean": r["sensor_mean"],
                                                "sensor_std": r["sensor_std"]})
            flow = {f: r[f] for f in FLOW_FIELDS}
            flow.update(id=dev, type=tname, k=k, t=t, truth=r["label"])
            publish_json(gateway, f"gateway/flows/{dev}", flow)
        publish_json(gateway, "gateway/tick", {"k": k, "t": t, "hour": round(hour, 3), "day": t // sim.MIN_PER_DAY + 1})
        publish_json(gateway, "sim/status", {
            "k": k, "t": t, "day": t // sim.MIN_PER_DAY + 1, "hour": round(hour, 3),
            "clock": f"Day {t // sim.MIN_PER_DAY + 1} {int(hour):02d}:{int(round((hour % 1) * 60)) % 60:02d}",
            "seconds_per_window": config.SECONDS_PER_WINDOW, "attacks": fleet.active_attacks(k),
            "wall": time.time()}, retain=True)
        if k % 30 == 0:
            log.info("tick k=%d  sim %s day %d  active attacks: %d", k, f"{int(hour):02d}:{int((hour % 1) * 60):02d}",
                     t // sim.MIN_PER_DAY + 1, sum(a["active"] for a in fleet.active_attacks(k)))
        k += 1
        next_tick += config.SECONDS_PER_WINDOW
        time.sleep(max(0.0, next_tick - time.monotonic()))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [device_sim] %(message)s")
    try:
        main()
    except KeyboardInterrupt:
        pass
