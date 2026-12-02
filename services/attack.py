"""Inject an attack or fault into a live device (for demonstrations).

    python -m services.attack CAM-02 "Mirai scan" --minutes 30
    python -m services.attack TH-01 "Device spoofing" --minutes 60 --spoof-src SP-02
    python -m services.attack --stop CAM-02        # stop attacks on one device
    python -m services.attack --stop all
    python -m services.attack --list
"""
import argparse
import sys
import time

from dna.simulation import sim
from services.mqtt_util import make_client, publish_json


def send(topic, payload):
    c = make_client("attack-cli")
    info = publish_json(c, topic, payload, qos=1)
    info.wait_for_publish(5)
    time.sleep(0.2)
    c.loop_stop()
    c.disconnect()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("device", nargs="?")
    ap.add_argument("kind", nargs="?", help="one of: " + ", ".join(sim.ATTACK_KINDS))
    ap.add_argument("--minutes", type=int, default=30, help="duration in simulated minutes")
    ap.add_argument("--spoof-src", help="device whose behaviour the rogue node copies (Device spoofing)")
    ap.add_argument("--stop", metavar="DEVICE", help="stop attacks on DEVICE (or 'all')")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args(argv)
    if a.list:
        print("\n".join(sim.ATTACK_KINDS))
        return 0
    if a.stop:
        send("control/stop", {"device_id": None if a.stop == "all" else a.stop})
        print(f"Stop command sent for {a.stop}.")
        return 0
    if not a.device or a.kind not in sim.ATTACK_KINDS:
        ap.error("give a device id and one of: " + ", ".join(sim.ATTACK_KINDS))
    send("control/attack", {"device_id": a.device, "kind": a.kind, "minutes": a.minutes, "spoof_src": a.spoof_src})
    print(f"Injected '{a.kind}' on {a.device} for {a.minutes} simulated minutes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
