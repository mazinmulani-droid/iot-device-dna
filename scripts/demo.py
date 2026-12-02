"""Live demo: inject all 8 attack/fault scenarios through the API and report what the system caught.
Requires the stack to be running (./run.sh).

    python -m scripts.demo                # 40 sim-minute episodes
    python -m scripts.demo --minutes 20
"""
import argparse
import time

import httpx

from dna import config
from services.device_sim import data_t

SCENARIOS = [("CAM-02", "Mirai scan"), ("BL-01", "DDoS flood"), ("LK-02", "Data exfiltration"),
             ("MS-01", "MQTT flooding"), ("TH-02", "False data injection"), ("TH-04", "Stuck sensor"),
             ("MS-03", "Intermittent link"), ("TH-01", "Device spoofing")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=int, default=40)
    ap.add_argument("--url", default=f"http://{config.API_HOST}:{config.API_PORT}")
    a = ap.parse_args()
    api = httpx.Client(base_url=a.url, timeout=10)
    st = api.get("/stats").json()
    if not st["sim"]["simulator_online"]:
        raise SystemExit("simulator is not running - start the stack with ./run.sh first")
    before = {i["id"] for i in api.get("/alerts", params={"status": "all", "limit": 1000}).json()}
    print(f"sim clock {st['sim']['clock']}: injecting {len(SCENARIOS)} scenarios for {a.minutes} sim-minutes ...")
    for dev, kind in SCENARIOS:
        api.post("/attacks", json={"device_id": dev, "kind": kind, "minutes": a.minutes}).raise_for_status()
        print(f"  -> {kind:<22} on {dev}")
    starts = {}
    for _ in range(20):            # simulator status is published once per simulated minute
        time.sleep(0.5)
        starts = {x["device_id"]: x["start_k"] for x in api.get("/attacks").json()["attacks"]}
        if len(starts) >= len(SCENARIOS):
            break
    wait = (a.minutes + 4) * config.SECONDS_PER_WINDOW
    print(f"waiting {wait:.0f} s for the episodes to play out ...")
    time.sleep(wait)
    every = api.get("/alerts", params={"status": "all", "limit": 1000}).json()
    inc = [i for i in every if i["id"] not in before]
    print(f"\n{'scenario':<22}{'device':<8}{'detected':<10}{'latency':<9}{'peak risk':<11}{'level':<10}suspected cause")
    caught = 0
    for dev, kind in SCENARIOS:
        t0 = data_t(starts[dev]) if dev in starts else None
        # new incidents, or an incident still open from an earlier run that this attack kept alive
        hits = sorted([i for i in every if i["device_id"] == dev and i["truth_label"] == kind and
                       (i["id"] not in before or (t0 is not None and i["last_sim_t"] >= t0))], key=lambda i: i["id"])
        if hits:
            caught += 1
            h = hits[-1]
            lat = (f"{h['start_sim_t'] - t0 + 1} min" if h["start_sim_t"] >= t0 else "ongoing") if t0 else "—"
            peak = max(x["peak_risk"] for x in hits)
            lvl = max(hits, key=lambda x: x["peak_risk"])["level"]
            print(f"{kind:<22}{dev:<8}{'yes':<10}{lat:<9}{peak:<11.1f}{lvl:<10}{h['suspected_cause']}")
        else:
            print(f"{kind:<22}{dev:<8}{'no':<10}{'—':<9}{'—':<11}{'—':<10}—")
    fp = [i for i in inc if i["truth_label"] == "benign"]
    print(f"\ndetected {caught}/{len(SCENARIOS)} scenarios · {len(fp)} incident(s) on benign devices during the demo")


if __name__ == "__main__":
    main()
