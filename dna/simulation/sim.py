"""IoT Device DNA - fleet telemetry simulator.

Ported unchanged from the experiment code (same seed and RNG order), so the offline
results reproduce the report. `build(inject_episodes=False)` returns the clean fleet trace
that the live MQTT simulator streams from.
Generates per-minute behavioural feature windows for a simulated smart-campus IoT fleet,
plus labelled attack / malfunction episodes in the test period.
"""
import numpy as np
import pandas as pd

RNG = np.random.default_rng(42)
DAYS_TRAIN, DAYS_TEST = 7, 3
MIN_PER_DAY = 1440

TYPES = {
    # name: base params (per minute)
    "TempHumidity": dict(rate=2.0, pay=48, pay_sd=3, dst=1, ports=1, topics=2, bout_extra=0, crit=0.3),
    "SmartPlug":    dict(rate=1.0, pay=96, pay_sd=8, dst=1, ports=1, topics=2, bout_extra=0, crit=0.6),
    "IPCamera":     dict(rate=0.6, pay=180, pay_sd=40, dst=2, ports=2, topics=3, bout_extra=11e6, crit=0.8),
    "SmartLock":    dict(rate=0.2, pay=64, pay_sd=6, dst=1, ports=1, topics=2, bout_extra=0, crit=1.0),
    "SmartBulb":    dict(rate=0.5, pay=72, pay_sd=5, dst=1, ports=1, topics=2, bout_extra=0, crit=0.3),
    "MotionSensor": dict(rate=0.8, pay=40, pay_sd=2, dst=1, ports=1, topics=1, bout_extra=0, crit=0.5),
}
N_PER_TYPE = 4
PREFIX = {"TempHumidity": "TH", "SmartPlug": "SP", "IPCamera": "CAM", "SmartLock": "LK",
          "SmartBulb": "BL", "MotionSensor": "MS"}

FEATURES = ["msg_rate", "payload_mean", "payload_std", "iat_mean", "iat_std", "bytes_out", "bytes_in",
            "out_in_ratio", "uniq_dst_ip", "uniq_dst_port", "syn_count", "failed_conn", "topic_count",
            "sensor_mean", "sensor_std"]


def activity(tname, hour, weekday):
    """Diurnal activity multiplier (occupancy-driven)."""
    occ = np.where((hour >= 8) & (hour < 19), 1.0, 0.15)
    occ = np.where(weekday >= 5, occ * 0.4 + 0.1, occ)
    eve = np.where((hour >= 18) & (hour < 23), 1.0, 0.1)
    if tname == "MotionSensor":
        return 0.12 + 1.6 * occ
    if tname == "IPCamera":
        return 0.6 + 0.8 * occ
    if tname in ("SmartPlug", "SmartBulb"):
        return 0.6 + 0.9 * np.maximum(occ, eve)
    if tname == "SmartLock":
        peaks = np.exp(-((hour - 8.5) ** 2) / 1.0) + np.exp(-((hour - 18) ** 2) / 1.5)
        return 0.6 + 3.0 * peaks * (weekday < 5)
    return np.ones_like(hour, dtype=float)


def sensor_signal(tname, t_min, hour, act, dev_off):
    n = len(t_min)
    if tname == "TempHumidity":   # temperature degC
        base = 24 + dev_off + 3.0 * np.sin(2 * np.pi * (hour - 9) / 24)
        return base + RNG.normal(0, 0.15, n), np.abs(RNG.normal(0.12, 0.03, n))
    if tname == "SmartPlug":      # power W
        on = RNG.random(n) < np.clip(0.25 * act, 0, 0.95)
        p = np.where(on, RNG.normal(450 + 40 * dev_off, 60, n), RNG.normal(3, 0.5, n))
        return p, np.where(on, np.abs(RNG.normal(25, 6, n)), np.abs(RNG.normal(0.4, 0.1, n)))
    if tname == "IPCamera":       # motion score 0-1
        m = np.clip(RNG.beta(1.2, 6, n) * act, 0, 1)
        return m, np.abs(RNG.normal(0.05, 0.02, n)) * act
    if tname == "SmartLock":      # battery %
        b = 95 - 0.0006 * t_min + dev_off
        return b + RNG.normal(0, 0.05, n), np.abs(RNG.normal(0.03, 0.01, n))
    if tname == "SmartBulb":      # brightness %
        on = RNG.random(n) < np.clip(0.4 * act, 0, 0.95)
        return np.where(on, RNG.normal(70, 8, n), 0.0), np.where(on, np.abs(RNG.normal(2, 0.5, n)), 0.0)
    # MotionSensor: events per window
    ev = RNG.poisson(0.9 * act)
    return ev.astype(float), np.sqrt(ev) * 0.3


def simulate_device(dev_id, tname, p):
    n = (DAYS_TRAIN + DAYS_TEST) * MIN_PER_DAY
    t = np.arange(n)
    hour = (t % MIN_PER_DAY) / 60.0
    weekday = (t // MIN_PER_DAY) % 7
    # per-device "firmware" signature
    k_rate = RNG.uniform(0.85, 1.15)
    k_pay = RNG.uniform(-6, 6)
    k_jit = RNG.uniform(0.02, 0.12)
    dev_off = RNG.normal(0, 1.0)
    act = activity(tname, hour, weekday)

    lam = p["rate"] * k_rate * (act if tname in ("MotionSensor", "SmartLock", "IPCamera") else np.ones(n))
    if tname == "TempHumidity":   # strictly periodic publisher
        msgs = np.full(n, round(p["rate"] * k_rate * 2) / 2) + RNG.choice([0, 0, 0, 0, 1, -1], n) * 0.5
    else:
        msgs = RNG.poisson(lam) + (RNG.random(n) < 0.2)  # + keepalive/heartbeat
    msgs = np.maximum(msgs, 0).astype(float)

    pay_mean = p["pay"] + k_pay + RNG.normal(0, p["pay_sd"] / np.sqrt(np.maximum(msgs, 1)))
    pay_std = np.where(msgs > 1, np.abs(RNG.normal(p["pay_sd"], p["pay_sd"] * 0.2, n)), 0.0)
    iat_mean = np.where(msgs > 0, 60.0 / np.maximum(msgs, 1), 60.0)
    iat_std = iat_mean * (k_jit + (tname not in ("TempHumidity",)) * 0.6) * np.abs(RNG.normal(1, 0.15, n))

    hdr = 66  # TCP/IP + MQTT fixed header overhead per publish
    bytes_out = msgs * (pay_mean + hdr) + 2 * hdr
    if p["bout_extra"]:
        bytes_out = bytes_out + p["bout_extra"] * k_rate * (0.7 + 0.3 * act) * np.abs(RNG.normal(1, 0.06, n))
    bytes_in = msgs * hdr * 0.6 + 2 * hdr + (p["bout_extra"] * 0.015 * k_rate if p["bout_extra"] else 0)
    bytes_in = bytes_in * np.abs(RNG.normal(1, 0.05, n))
    uniq_ip = np.full(n, p["dst"], float) + (RNG.random(n) < 0.01)  # occasional DNS/NTP
    uniq_port = np.full(n, p["ports"], float) + (RNG.random(n) < 0.01)
    syn = RNG.poisson(0.05, n).astype(float) + (tname == "IPCamera") * RNG.poisson(0.3, n)
    failed = RNG.poisson(0.01, n).astype(float)
    topics = np.minimum(p["topics"], np.maximum(1, msgs)).astype(float)
    s_mean, s_std = sensor_signal(tname, t, hour, act, dev_off)

    df = pd.DataFrame(dict(device_id=dev_id, device_type=tname, t=t, day=t // MIN_PER_DAY, hour=hour,
                           msg_rate=msgs, payload_mean=pay_mean, payload_std=pay_std, iat_mean=iat_mean,
                           iat_std=iat_std, bytes_out=bytes_out, bytes_in=bytes_in, uniq_dst_ip=uniq_ip,
                           uniq_dst_port=uniq_port, syn_count=syn, failed_conn=failed, topic_count=topics,
                           sensor_mean=s_mean, sensor_std=s_std))
    df["label"] = "benign"
    return df


# ------------------------- attack / fault injection --------------------------------------
def inject(df, dev, start, dur, kind, spoof_src=None):
    m = (df.device_id == dev) & (df.t >= start) & (df.t < start + dur)
    idx = df.index[m]
    k = len(idx)
    r = lambda lo, hi: RNG.uniform(lo, hi, k)
    if kind == "Mirai scan":
        df.loc[idx, "uniq_dst_ip"] = RNG.integers(40, 320, k)
        df.loc[idx, "uniq_dst_port"] = 2 + RNG.integers(0, 2, k)
        df.loc[idx, "syn_count"] = RNG.integers(150, 1400, k)
        df.loc[idx, "failed_conn"] = (df.loc[idx, "syn_count"] * r(0.85, 0.98)).round()
        df.loc[idx, "bytes_out"] += df.loc[idx, "syn_count"] * 74
    elif kind == "DDoS flood":
        df.loc[idx, "syn_count"] = RNG.integers(2000, 20000, k)
        df.loc[idx, "bytes_out"] = df.loc[idx, "bytes_out"] + df.loc[idx, "syn_count"] * r(60, 600)
        df.loc[idx, "uniq_dst_ip"] = df.loc[idx, "uniq_dst_ip"] + 1
        df.loc[idx, "iat_mean"] = df.loc[idx, "iat_mean"] * r(0.6, 0.9)
    elif kind == "Data exfiltration":
        df.loc[idx, "uniq_dst_ip"] = df.loc[idx, "uniq_dst_ip"] + 1
        df.loc[idx, "uniq_dst_port"] = df.loc[idx, "uniq_dst_port"] + 1
        base = df.loc[idx, "bytes_out"]
        df.loc[idx, "bytes_out"] = base * r(1.25, 1.6) + r(1.5e5, 4e5)
        df.loc[idx, "syn_count"] = df.loc[idx, "syn_count"] + RNG.integers(1, 4, k)
    elif kind == "MQTT flooding":
        f = r(8, 40)
        df.loc[idx, "msg_rate"] = (df.loc[idx, "msg_rate"] + 1) * f
        df.loc[idx, "topic_count"] = RNG.integers(5, 40, k)
        df.loc[idx, "iat_mean"] = 60 / df.loc[idx, "msg_rate"]
        df.loc[idx, "iat_std"] = df.loc[idx, "iat_mean"] * r(0.1, 0.4)
        df.loc[idx, "bytes_out"] = df.loc[idx, "bytes_out"] + df.loc[idx, "msg_rate"] * 110
    elif kind == "False data injection":
        cur = df.loc[idx, "sensor_mean"]
        df.loc[idx, "sensor_mean"] = cur * r(1.3, 1.6) + np.sign(cur.mean() + 1e-9) * r(4, 9)
        df.loc[idx, "sensor_std"] = df.loc[idx, "sensor_std"] * r(0.2, 3.0)
    elif kind == "Stuck sensor":
        df.loc[idx, "sensor_mean"] = df.loc[idx[0], "sensor_mean"]
        df.loc[idx, "sensor_std"] = 0.0
        df.loc[idx, "payload_std"] = 0.0
    elif kind == "Intermittent link":
        keep = RNG.random(k) < 0.25
        df.loc[idx, "msg_rate"] = np.where(keep, df.loc[idx, "msg_rate"], 0)
        df.loc[idx, "iat_mean"] = np.where(keep, df.loc[idx, "iat_mean"] * r(2, 4), 60)
        df.loc[idx, "iat_std"] = df.loc[idx, "iat_mean"] * r(0.8, 1.5)
        df.loc[idx, "syn_count"] = df.loc[idx, "syn_count"] + RNG.integers(2, 8, k)
        df.loc[idx, "failed_conn"] = df.loc[idx, "failed_conn"] + RNG.integers(1, 6, k)
        df.loc[idx, "bytes_out"] = df.loc[idx, "bytes_out"] * np.where(keep, 1, 0.05)
    elif kind == "Device spoofing":
        src = df[(df.device_id == spoof_src) & (df.t >= start) & (df.t < start + dur)]
        for c in ["msg_rate", "payload_mean", "payload_std", "iat_mean", "iat_std", "bytes_in", "bytes_out",
                  "topic_count"]:
            df.loc[idx, c] = src[c].values[:k]
        df.loc[idx, "uniq_dst_ip"] = df.loc[idx, "uniq_dst_ip"] + 1
    df.loc[idx, "label"] = kind


ATTACK_KINDS = ["Mirai scan", "DDoS flood", "Data exfiltration", "MQTT flooding",
                "False data injection", "Stuck sensor", "Intermittent link", "Device spoofing"]


def build(inject_episodes=True, seed=42):
    """Simulate the 10-day fleet trace. Reseeds the generator so every call is reproducible."""
    global RNG
    RNG = np.random.default_rng(seed)
    frames, devices = [], []
    for tname, p in TYPES.items():
        for i in range(N_PER_TYPE):
            dev = f"{PREFIX[tname]}-{i + 1:02d}"
            devices.append((dev, tname))
            frames.append(simulate_device(dev, tname, p))
    df = pd.concat(frames, ignore_index=True)
    D = MIN_PER_DAY
    T0 = DAYS_TRAIN * D
    episodes = [
        ("CAM-02", T0 + 9 * 60 + 10, 95, "Mirai scan", None),
        ("SP-03", T0 + 14 * 60, 120, "Mirai scan", None),
        ("CAM-02", T0 + 11 * 60 + 30, 45, "DDoS flood", None),
        ("BL-01", T0 + D + 3 * 60, 60, "DDoS flood", None),
        ("CAM-04", T0 + D + 1 * 60, 150, "Data exfiltration", None),
        ("LK-02", T0 + 2 * D + 2 * 60, 90, "Data exfiltration", None),
        ("MS-01", T0 + 16 * 60, 40, "MQTT flooding", None),
        ("TH-03", T0 + D + 20 * 60, 30, "MQTT flooding", None),
        ("TH-02", T0 + D + 10 * 60, 180, "False data injection", None),
        ("SP-04", T0 + 2 * D + 13 * 60, 120, "False data injection", None),
        ("TH-04", T0 + 2 * D + 6 * 60, 240, "Stuck sensor", None),
        ("MS-03", T0 + D + 13 * 60, 120, "Intermittent link", None),
        ("TH-01", T0 + 2 * D + 15 * 60, 90, "Device spoofing", "SP-02"),
    ]
    if inject_episodes:
        for dev, st, dur, kind, src in episodes:
            inject(df, dev, st, dur, kind, src)
    return df, devices, episodes


if __name__ == "__main__":
    df, devices, eps = build()
    print(df.shape, df.device_id.unique())
