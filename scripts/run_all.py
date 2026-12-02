"""Start the whole IoT Device DNA stack with one command and stop it with Ctrl+C.

    python -m scripts.run_all            # broker, collector, scorer, simulator, API + dashboard
    python -m scripts.run_all --no-sim   # everything except the device simulator
    python -m scripts.run_all --reset    # wipe the database history first
"""
import argparse
import asyncio
from collections import deque
import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser

from dna import config
from dna.detectors import BUNDLE_FILE
from services.broker import broker_running

PY = sys.executable
sys.stdout.reconfigure(line_buffering=True)   # supervisor messages appear immediately, even when piped
sys.stderr.reconfigure(line_buffering=True)

_print_lock = threading.Lock()
_ERROR_MARKERS = ("ERROR", "CRITICAL", "WARNING", "Traceback", "Exception", "Error:", "failed")


def _emit(msg: str, stream=sys.stdout):
    safe = config.redact_secrets(msg)
    with _print_lock:
        print(safe, file=stream, flush=True)


class _RedactingFormatter(logging.Formatter):
    def format(self, record):
        return config.redact_secrets(super().format(record))


class _ForwardFilter(logging.Filter):
    def __init__(self, name: str):
        super().__init__()
        self.svc = name

    def filter(self, record):
        if self.svc == "api":
            return True
        if record.levelno >= logging.WARNING:
            return True
        return "listening on" in record.getMessage()


def _configure_in_process_logging():
    fmt = _RedactingFormatter("%(asctime)s [%(name)s] %(levelname)s %(message)s")
    for lib_name, lvl in (("amqtt", logging.ERROR), ("transitions", logging.WARNING),
                          ("pgserver", logging.WARNING), ("uvicorn.access", logging.WARNING)):
        logging.getLogger(lib_name).setLevel(lvl)

    def _attach(logger_name: str, file_name: str, svc_tag: str, level=logging.INFO):
        lg = logging.getLogger(logger_name)
        lg.handlers.clear()
        lg.setLevel(level)
        lg.propagate = False
        fh = logging.FileHandler(config.LOG_DIR / f"{file_name}.log", encoding="utf-8")
        fh.setFormatter(fmt)
        lg.addHandler(fh)
        sh = logging.StreamHandler(sys.stderr if svc_tag == "api" else sys.stdout)
        sh.setFormatter(_RedactingFormatter(f"  [{svc_tag}] %(message)s"))
        sh.addFilter(_ForwardFilter(svc_tag))
        lg.addHandler(sh)

    for svc in ("broker", "collector", "scorer", "device_sim", "api"):
        _attach(svc, svc, svc)
    _attach("uvicorn", "api", "api")
    _attach("uvicorn.error", "api", "api")


def step(msg):
    _emit(f"\033[1m>\033[0m {msg}")


def _is_error_line(line: str) -> bool:
    return any(m in line for m in _ERROR_MARKERS)


def _should_forward(name: str, line: str) -> bool:
    if name == "api":
        return True
    return _is_error_line(line) or "listening on" in line


def _pump_logs(name: str, stream, log_path):
    with open(log_path, "a", encoding="utf-8") as log:
        log.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} starting {name} =====\n")
        log.flush()
        try:
            for raw in stream:
                safe = config.redact_secrets(raw)
                log.write(safe)
                log.flush()
                if _should_forward(name, safe):
                    target = sys.stderr if _is_error_line(safe) else sys.stdout
                    _emit(f"  [{name}] {safe.rstrip()}", stream=target)
        finally:
            stream.close()


def _dump_log_tail(name: str, lines: int = 30):
    log_path = config.LOG_DIR / f"{name}.log"
    if not log_path.exists():
        return
    try:
        with open(log_path, encoding="utf-8", errors="replace") as fh:
            tail = deque(fh, maxlen=lines)
        for line in tail:
            stripped = line.rstrip()
            if stripped and not stripped.startswith("====="):
                _emit(f"  [{name}:log] {stripped}", stream=sys.stderr)
    except OSError:
        pass


def start(name, args):
    log_path = config.LOG_DIR / f"{name}.log"
    p = subprocess.Popen(
        [PY, *args],
        cwd=config.ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        encoding="utf-8",
        errors="replace",
    )
    t = threading.Thread(target=_pump_logs, args=(name, p.stdout, log_path), daemon=True)
    t.start()
    p._log_thread = t
    _emit(f"  {name:<11} pid {p.pid:<7} log {log_path}")
    return name, p


def wait_port(host, port, timeout=20, proc=None):
    probe = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    t0 = time.time()
    while time.time() - t0 < timeout:
        if proc is not None and proc.poll() is not None:
            return False
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex((probe, port)) == 0:
                return True
        time.sleep(0.3)
    return False


def last_sim_minute():
    """Absolute tick to resume from: the newest stored window's minute (None for an empty database)."""
    eng = None
    try:
        from sqlalchemy import text
        from dna.db.session import engine
        eng = engine()
        with eng.connect() as c:
            return c.execute(text("select sim_t from feature_windows order by id desc limit 1")).scalar()
    except Exception:
        return None
    finally:
        if eng is not None:
            eng.dispose()


def _stop_procs(procs):
    for _, p in reversed(procs):
        if p.poll() is None:
            p.terminate()
    for _, p in procs:
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()
        if getattr(p, "_log_thread", None) is not None:
            p._log_thread.join(0.3)


def _run_supervised_thread(name, target, stop_event):
    log = logging.getLogger(name)
    restarts = []
    while not stop_event.is_set():
        try:
            target()
            if stop_event.is_set():
                return
            code_msg = "exited unexpectedly"
        except BaseException:
            log.exception("%s crashed", name)
            code_msg = "crashed"
        recent = [t for t in restarts if time.time() - t < 600]
        if len(recent) >= 5:
            _emit(f"  ! {name} keeps failing; giving up - see {config.LOG_DIR / (name + '.log')}", stream=sys.stderr)
            return
        delay = 2 ** len(recent)
        _emit(f"  ! {name} {code_msg}; restarting in {delay}s", stream=sys.stderr)
        restarts = recent + [time.time()]
        if stop_event.wait(delay):
            return


def _run_in_process(a):
    _configure_in_process_logging()
    from services import broker, collector, scorer
    import uvicorn

    stop_event = threading.Event()
    if broker_running():
        _emit(f"  broker      already listening on {config.MQTT_HOST}:{config.MQTT_PORT} (using it)")
    else:
        threading.Thread(
            target=_run_supervised_thread,
            args=("broker", lambda: asyncio.run(broker.main()), stop_event),
            daemon=True,
        ).start()
        if not wait_port(config.MQTT_HOST, config.MQTT_PORT, timeout=20):
            _dump_log_tail("broker")
            sys.exit("MQTT broker did not start - see broker.log")
        _emit(f"  broker      thread     log {config.LOG_DIR / 'broker.log'}")

    api_port = config.resolve_api_port()
    if not (1 <= api_port <= 65535):
        sys.exit(f"invalid API port: {api_port}")

    srv = uvicorn.Server(uvicorn.Config(
        "api.main:app",
        host=config.API_HOST,
        port=api_port,
        log_level="info",
        access_log=False,
        log_config=None,
    ))
    url = f"http://{config.API_HOST}:{api_port}/"

    def _start_workers():
        while not srv.started and not stop_event.is_set():
            time.sleep(0.1)
        if stop_event.is_set() or not srv.started:
            return
        step(f"Dashboard:  {url}")
        step(f"API docs:   {url}docs")
        if not a.no_browser:
            webbrowser.open(url)
        for svc_name, fn in (("collector", collector.main), ("scorer", scorer.main)):
            threading.Thread(target=_run_supervised_thread, args=(svc_name, fn, stop_event), daemon=True).start()
            _emit(f"  {svc_name:<11} thread     log {config.LOG_DIR / (svc_name + '.log')}")
        if not a.no_sim:
            if not stop_event.wait(2):
                from services import device_sim
                threading.Thread(target=_run_supervised_thread, args=("device_sim", device_sim.main, stop_event),
                                 daemon=True).start()
                _emit(f"  device_sim  thread     log {config.LOG_DIR / 'device_sim.log'}")
        step('Try an attack:  python -m services.attack CAM-02 "Mirai scan" --minutes 20')

    threading.Thread(target=_start_workers, daemon=True).start()
    _emit(f"  api         in-process log {config.LOG_DIR / 'api.log'}")
    try:
        srv.run()
    except BaseException as e:
        logging.getLogger("api").exception("API server failed: %s", config.redact_secrets(str(e)))
        sys.exit(1)
    finally:
        stop_event.set()
    if not srv.started:
        _emit(f"  ! API server failed to bind {config.API_HOST}:{api_port}", stream=sys.stderr)
        _dump_log_tail("api")
        sys.exit(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-sim", action="store_true", help="do not start the device simulator")
    ap.add_argument("--reset", action="store_true", help="drop and recreate all tables first")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--in-process", action="store_true",
                    default=os.getenv("DNA_IN_PROCESS") == "1",
                    help="run services as threads inside one process (low-memory containers)")
    a = ap.parse_args()

    if not (config.MODELS_DIR / BUNDLE_FILE).exists():
        step("No trained models found - training them now (about 1-2 minutes) ...")
        subprocess.run([PY, "-m", "scripts.train"], cwd=config.ROOT, check=False)

    step("Starting PostgreSQL and preparing the schema ...")
    init = [PY, "-m", "scripts.init_db"] + (["--reset"] if a.reset else [])
    res = subprocess.run(init, cwd=config.ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace")
    for line in (res.stdout or "").splitlines():
        _emit(line, stream=sys.stderr if res.returncode != 0 else sys.stdout)
    if res.returncode != 0:
        sys.exit("database initialisation failed")

    if not a.reset and "SIM_START_MINUTE" not in os.environ:
        last = last_sim_minute()
        if last is not None:            # continue the campus clock where the previous run stopped
            os.environ["SIM_START_MINUTE"] = str(last + 1)
            config.SIM_START_MINUTE = int(last) + 1

    if a.in_process:
        step("Starting services (in-process) ...")
        _run_in_process(a)
        return

    procs = []
    stopping = False

    def stop(*_, exit_code=0):
        nonlocal stopping
        if stopping:
            return
        stopping = True
        print(flush=True)
        step("Stopping services ...")
        _stop_procs(procs)
        step("Stopped. (PostgreSQL keeps running in the background; `python -m scripts.db stop` stops it.)")
        sys.exit(exit_code)

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    step("Starting services ...")
    try:
        if broker_running():
            _emit(f"  broker      already listening on {config.MQTT_HOST}:{config.MQTT_PORT} (using it)")
        else:
            broker_entry = start("broker", ["-m", "services.broker"])
            procs.append(broker_entry)
            if not wait_port(config.MQTT_HOST, config.MQTT_PORT, proc=broker_entry[1]):
                broker_entry[1]._log_thread.join(0.3)
                _dump_log_tail("broker")
                sys.exit("MQTT broker did not start - see broker.log")

        api_port = config.resolve_api_port()
        if not (1 <= api_port <= 65535):
            sys.exit(f"invalid API port: {api_port}")
        api_entry = start("api", [
            "-m", "uvicorn", "api.main:app",
            "--host", config.API_HOST,
            "--port", str(api_port),
            "--log-level", "info",
            "--no-access-log",
        ])
        procs.append(api_entry)
        url = f"http://{config.API_HOST}:{api_port}/"
        if not wait_port(config.API_HOST, api_port, 30, proc=api_entry[1]):
            api_entry[1]._log_thread.join(0.3)
            _emit(f"  ! API server failed to bind {config.API_HOST}:{api_port}", stream=sys.stderr)
            _dump_log_tail("api")
            sys.exit(1)

        step(f"Dashboard:  {url}")
        step(f"API docs:   {url}docs")
        if not a.no_browser:
            webbrowser.open(url)

        procs.append(start("collector", ["-m", "services.collector"]))
        procs.append(start("scorer", ["-m", "services.scorer"]))
        if not a.no_sim:
            time.sleep(2)
            procs.append(start("device_sim", ["-m", "services.device_sim"]))

        step('Try an attack:  python -m services.attack CAM-02 "Mirai scan" --minutes 20')
        step("Press Ctrl+C to stop everything.")

        # supervise: restart a crashed service with back-off (max 5 restarts per service per 10 minutes)
        restarts = {}
        while True:
            time.sleep(2)
            for i, (name, p) in enumerate(procs):
                if p.poll() is None or stopping:
                    continue
                p._log_thread.join(0.3)
                log_path = config.LOG_DIR / (name + ".log")
                if name != "api":
                    _dump_log_tail(name, lines=15)
                recent = [t for t in restarts.get(name, []) if time.time() - t < 600]
                if len(recent) >= 5:
                    _emit(f"  ! {name} keeps exiting (code {p.returncode}); giving up - see {log_path}", stream=sys.stderr)
                    if name == "api":
                        _dump_log_tail("api")
                        stop(exit_code=1)
                    procs.pop(i)
                    break
                delay = 2 ** len(recent)
                _emit(f"  ! {name} exited with code {p.returncode}; restarting in {delay}s - see {log_path}", stream=sys.stderr)
                time.sleep(delay)
                restarts[name] = recent + [time.time()]
                procs[i] = start(name, p.args[1:])
                break
    finally:
        if not stopping:
            stopping = True
            _stop_procs(procs)


if __name__ == "__main__":
    main()
