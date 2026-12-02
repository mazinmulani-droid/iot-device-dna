"""Start the whole IoT Device DNA stack with one command and stop it with Ctrl+C.

    python -m scripts.run_all            # broker, collector, scorer, simulator, API + dashboard
    python -m scripts.run_all --no-sim   # everything except the device simulator
    python -m scripts.run_all --reset    # wipe the database history first
"""
import argparse
import signal
import subprocess
import sys
import time
import webbrowser

from dna import config
from dna.detectors import BUNDLE_FILE
from services.broker import broker_running

PY = sys.executable
sys.stdout.reconfigure(line_buffering=True)   # supervisor messages appear immediately, even when piped


def step(msg):
    print(f"\033[1m>\033[0m {msg}", flush=True)


def start(name, args):
    log = open(config.LOG_DIR / f"{name}.log", "a")
    log.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} starting {name} =====\n")
    log.flush()
    p = subprocess.Popen([PY, *args], cwd=config.ROOT, stdout=log, stderr=subprocess.STDOUT)
    print(f"  {name:<11} pid {p.pid:<7} log {config.LOG_DIR / (name + '.log')}")
    return name, p


def wait_port(host, port, timeout=20):
    import socket
    t0 = time.time()
    while time.time() - t0 < timeout:
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex((host, port)) == 0:
                return True
        time.sleep(0.3)
    return False


def last_sim_minute():
    """Absolute tick to resume from: the newest stored window's minute (None for an empty database)."""
    try:
        from sqlalchemy import text
        from dna.db.session import engine
        with engine().connect() as c:
            return c.execute(text("select sim_t from feature_windows order by id desc limit 1")).scalar()
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-sim", action="store_true", help="do not start the device simulator")
    ap.add_argument("--reset", action="store_true", help="drop and recreate all tables first")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()

    if not (config.MODELS_DIR / BUNDLE_FILE).exists():
        step("No trained models found - training them now (about 1-2 minutes) ...")
        subprocess.run([PY, "-m", "scripts.train"], cwd=config.ROOT, check=False)

    step("Starting PostgreSQL and preparing the schema ...")
    init = [PY, "-m", "scripts.init_db"] + (["--reset"] if a.reset else [])
    if subprocess.run(init, cwd=config.ROOT).returncode != 0:
        sys.exit("database initialisation failed")

    import os
    if not a.reset and "SIM_START_MINUTE" not in os.environ:
        last = last_sim_minute()
        if last is not None:            # continue the campus clock where the previous run stopped
            os.environ["SIM_START_MINUTE"] = str(last + 1)

    procs = []
    step("Starting services ...")
    if broker_running():
        print(f"  broker      already listening on {config.MQTT_HOST}:{config.MQTT_PORT} (using it)")
    else:
        procs.append(start("broker", ["-m", "services.broker"]))
        if not wait_port(config.MQTT_HOST, config.MQTT_PORT):
            sys.exit("MQTT broker did not start - see broker.log")
    procs.append(start("collector", ["-m", "services.collector"]))
    procs.append(start("scorer", ["-m", "services.scorer"]))
    procs.append(start("api", ["-m", "uvicorn", "api.main:app", "--host", config.API_HOST,
                               "--port", str(config.API_PORT), "--log-level", "warning"]))
    if not a.no_sim:
        time.sleep(1)
        procs.append(start("device_sim", ["-m", "services.device_sim"]))
    url = f"http://{config.API_HOST}:{config.API_PORT}/"
    if wait_port(config.API_HOST, config.API_PORT, 30):
        step(f"Dashboard:  {url}")
        step(f"API docs:   {url}docs")
        if not a.no_browser:
            webbrowser.open(url)
    step('Try an attack:  python -m services.attack CAM-02 "Mirai scan" --minutes 20')
    step("Press Ctrl+C to stop everything.")

    stopping = False

    def stop(*_):
        nonlocal stopping
        if stopping:
            return
        stopping = True
        print()
        step("Stopping services ...")
        for name, p in reversed(procs):
            p.terminate()
        for name, p in procs:
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
        step("Stopped. (PostgreSQL keeps running in the background; `python -m scripts.db stop` stops it.)")
        sys.exit(0)

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    # supervise: restart a crashed service with back-off (max 5 restarts per service per 10 minutes)
    restarts = {}
    while True:
        time.sleep(2)
        for i, (name, p) in enumerate(procs):
            if p.poll() is None or stopping:
                continue
            log_path = config.LOG_DIR / (name + ".log")
            recent = [t for t in restarts.get(name, []) if time.time() - t < 600]
            if len(recent) >= 5:
                print(f"  ! {name} keeps exiting (code {p.returncode}); giving up - see {log_path}")
                procs.pop(i)
                break
            delay = 2 ** len(recent)
            print(f"  ! {name} exited with code {p.returncode}; restarting in {delay}s - see {log_path}")
            time.sleep(delay)
            restarts[name] = recent + [time.time()]
            procs[i] = start(name, p.args[1:])
            break


if __name__ == "__main__":
    main()
