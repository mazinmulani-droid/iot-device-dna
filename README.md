# IoT Device DNA

**ML-based behavioural fingerprinting and security anomaly detection for IoT fleets**
B.Tech. (IIoT) project, Department of ECE, NIT Kurukshetra.
Muaaj Rafik Mulani (123109017) · Jay Takalgavankar (123109040) · Guide: Mr. Rajendra Kumar.

The system learns how every IoT device normally behaves on the network (its "Device DNA"),
checks that each device still behaves like itself and like its declared class, and turns
deviations into a 0–100 risk score, an incident log and a live dashboard.

```
24 simulated devices ──MQTT──▶ broker ──▶ collector ──▶ PostgreSQL ◀── scorer (IF + AE + DNA ensemble,
 (6 classes, paho-mqtt)        (amqtt /     (17 features    (5 tables)       2-of-3 alert rule, identity
 + gateway flow meter          Mosquitto)    per minute)        ▲            check, risk score, incidents)
                                                                │
                                         web dashboard ◀── FastAPI REST API
```

## Results (offline evaluation, test days 8–10, 345,600 windows)

| | value |
|---|---|
| Device-class identification (Random Forest on 15-min DNA vectors) | **98.85 %** accuracy |
| Individual-device identification | 78.7 % |
| Ensemble ROC-AUC | **0.966** |
| Ensemble F1 with 2-of-3 alert rule (precision / recall) | **0.937** (0.972 / 0.904) |
| Attack & fault episodes detected | **12 / 13**, all within 2 minutes |
| False alarms | 0.389 per device per day |
| Spoofed TH-01 (identity clone) | detected; p(claimed class) fell from 0.962 to 0.000 |

`python -m scripts.train` reproduces these numbers and prints them next to the values quoted in the report.

## Quick start

```bash
./run.sh                 # first run creates the venv, trains models if needed, starts everything
```

Then open http://127.0.0.1:8000 (dashboard) and http://127.0.0.1:8000/docs (API). Stop with Ctrl+C.

Inject an attack from the dashboard (**inject attack →**) or the command line:

```bash
python -m services.attack CAM-02 "Mirai scan" --minutes 20
python -m services.attack TH-01 "Device spoofing" --minutes 60
python -m services.attack --list
```

Options: `./run.sh --reset` (wipe history), `--no-sim` (no simulator), `--no-browser`.
The launcher supervises every service and restarts one that crashes (with back-off), and the simulator
clock resumes from the last stored minute.

### Dashboard tips
* `⌘K` / `Ctrl+K` (or `/`) opens the command palette: jump to any device or section, export, inject an attack.
* `a` opens the attack dialog, `Esc` closes the device panel. A device panel has a shareable URL (`#device=LK-02`).
* The bottom status bar shows measured API latency, database, broker, scorer lag and the running build.
* Incidents and per-device feature windows export to CSV from the dashboard.

### Requirements
Python 3.10+ (3.12 recommended). Nothing else: PostgreSQL 16 runs embedded (`pgserver`) and the MQTT
broker is the pure-Python `amqtt`, so no admin rights or Homebrew are needed. To use your own servers
instead, set `DATABASE_URL` (any SQLAlchemy URL) and start Mosquitto on port 1883. The launcher detects
a running broker and uses it. See `.env.example`.

## Project layout

| path | what it does |
|---|---|
| `dna/simulation/sim.py` | Fleet simulator: 24 devices, 6 classes, per-device "firmware" signature, 8 attack/fault scenarios |
| `dna/features.py` | 17-feature behavioural set (report Table 3), log scaling, 24-dim DNA vectors |
| `dna/detectors.py` | Isolation Forest, autoencoder, per-device Mahalanobis DNA distance, ensemble, saved model bundle |
| `dna/risk.py` | Exceedance, EWMA, risk score `R = 100·min(1, 0.7·A·(0.6+0.4C) + 0.3M)`, levels, 2-of-3 rule |
| `dna/training.py` | Offline training + evaluation (all 5 detectors, fingerprinting, risk) |
| `dna/db/` | SQLAlchemy schema: `devices`, `feature_windows`, `fingerprints`, `risk_scores`, `incidents` |
| `services/device_sim.py` | 24 MQTT device clients + gateway flow meter, live attack injection |
| `services/collector.py` | Subscribes `campus/#`, `gateway/#`; writes one window per device per minute |
| `services/scorer.py` | Live scoring, identity check, risk, incident lifecycle + suspected cause |
| `services/broker.py` | Embedded MQTT broker (skipped if Mosquitto is already running) |
| `api/main.py` | FastAPI: REST endpoints + serves the dashboard |
| `dashboard/` | Web dashboard (HTML/CSS/JS + Plotly.js), dark terminal design (see `../DESIGN.md`) |
| `scripts/` | `train`, `init_db`, `figures` (report figures), `run_all`, `db` (PostgreSQL control) |
| `tests/` | pytest: maths, features, live-vs-offline score equivalence, full API flow |

## REST API (report Table 6, plus extras)

| method | endpoint | description |
|---|---|---|
| GET | `/devices` | devices with current risk level |
| GET | `/devices/{id}/fingerprint` | baseline DNA profile + identity-consistency score |
| GET | `/devices/{id}/risk?from=&to=&limit=` | risk-score time series |
| GET | `/alerts?level=High&status=active` | incidents filtered by minimum severity / status |
| POST | `/alerts/{id}/ack` | `{"action": "ack" \| "close" \| "reopen", "note": ...}` |
| POST | `/models/retrain` | re-learn a device baseline after an approved firmware update |
| GET | `/devices/{id}/windows`, `/fleet/heatmap`, `/fleet/timeline` | raw windows and fleet views |
| GET/POST | `/attacks`, `/attacks/stop` | simulation control (demo) |
| GET | `/health`, `/stats`, `/evaluation`, `/evaluation/roc` | system status, KPIs, offline results |

## How the live pipeline works

* Each simulated minute lasts `SECONDS_PER_WINDOW` real seconds (default 2 s). The simulator streams
  benign behaviour from test days 8–10 of the same generator the models were trained on, starting at day 8 08:00.
* Devices publish one MQTT message per reading on `campus/<type>/<id>` (QoS 1, padded to the device's
  payload size) plus an edge digest of sensor values.
* **Simulation note:** network-level features that MQTT alone cannot see (TCP SYNs, destination IPs/ports,
  byte counts, timing statistics) come from a simulated **gateway flow meter** (`gateway/flows/<id>`), the
  way a NetFlow/IPFIX exporter at the campus gateway would report them. The collector cross-checks
  the observed MQTT message count against it (`observed_msgs`).
* The scorer uses the identity check on a rolling 15-minute DNA vector (the offline evaluation used fixed
  blocks). A sustained identity mismatch (≥ 5 windows) counts as an alert on its own.
* `truth_label` in the database is the simulator's ground truth. It is stored for evaluation only and never used for detection.

## Development

```bash
VENV=~/.venvs/iot-device-dna
$VENV/bin/python -m scripts.train        # retrain + verify against the report
$VENV/bin/python -m scripts.figures      # regenerate report figures into data/figures/
$VENV/bin/python -m pytest -q            # 18 tests (uses a temporary SQLite DB)
$VENV/bin/python -m scripts.db status    # embedded PostgreSQL: status | start | stop | psql "<sql>"
```

Logs: `~/.local/share/iot-device-dna/logs/`. The virtual environment and database live outside the project
folder because the project sits in an iCloud-synced directory.

## Limitations

Telemetry is simulated, so absolute scores are optimistic compared with real networks. False-data injection on a
smart plug stays inside the plug's normal power envelope and is not detected (see report Chapter 7).
Mitigation is recommended in each incident, never executed automatically.
