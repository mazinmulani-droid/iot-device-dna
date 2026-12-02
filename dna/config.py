"""Central settings. Every value can be overridden with an environment variable or a .env file."""
import os
import re
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

# Runtime data (PostgreSQL cluster, logs) lives outside the project folder, because the
# project sits in an iCloud-synced directory and databases must not be synced.
DATA_HOME = Path(os.getenv("DNA_DATA_HOME", Path.home() / ".local/share/iot-device-dna"))
PGDATA = Path(os.getenv("DNA_PGDATA", DATA_HOME / "pgdata"))
LOG_DIR = Path(os.getenv("DNA_LOG_DIR", DATA_HOME / "logs"))
MODELS_DIR = Path(os.getenv("DNA_MODELS_DIR", ROOT / "models"))
REPORT_DIR = ROOT / "data"

DB_NAME = os.getenv("DNA_DB_NAME", "iot_dna")
# Empty -> use the embedded PostgreSQL (pgserver). Any SQLAlchemy URL works, e.g.
# postgresql+psycopg://user:pass@localhost/iot_dna  or  sqlite:///iot_dna.sqlite
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

MQTT_HOST = os.getenv("MQTT_HOST", "127.0.0.1")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MQTT_QOS = int(os.getenv("MQTT_QOS", "1"))

# 1 simulated minute (one feature window) lasts this many real seconds.
SECONDS_PER_WINDOW = float(os.getenv("SECONDS_PER_WINDOW", "2"))
# Simulated clock start: test day 8 (index 7) at 08:00.
SIM_START_MINUTE = int(os.getenv("SIM_START_MINUTE", str(7 * 1440 + 8 * 60)))

API_HOST = os.getenv("API_HOST") or "127.0.0.1"

# Public deployments: write actions (attacks, retrain, incident actions) need this key. Empty = open.
DEMO_PASSWORD = os.getenv("DEMO_PASSWORD", "")
# Keep only the last N hours of windows/scores (0 = keep everything). Used on small hosted databases.
RETENTION_HOURS = float(os.getenv("RETENTION_HOURS", "0"))
DB_POOL_SIZE = int(os.getenv("DB_POOL_SIZE", "5"))

# Incident lifecycle
INCIDENT_CLOSE_AFTER = int(os.getenv("INCIDENT_CLOSE_AFTER", "10"))  # quiet windows before auto-resolve

_URI_CRED_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://[^:/@\s]+:)([^@\s]+)(@)")
_KV_SECRET_RE = re.compile(
    r"(?i)(\b(?:database_url|demo_password|x-demo-key|pgpassword|password|passwd)\s*[:=]\s*)([^\s,;'\"]+)"
)


def resolve_api_port() -> int:
    """Resolve the HTTP bind port from API_PORT, Render's PORT, or local default 8000."""
    return int(os.getenv("API_PORT") or os.getenv("PORT") or "8000")


API_PORT = resolve_api_port()


def redact_secrets(text: str) -> str:
    """Mask database URIs, passwords, and demo keys before forwarding logs."""
    if not text:
        return text
    out = _URI_CRED_RE.sub(r"\1***\3", text)
    out = _KV_SECRET_RE.sub(r"\1***", out)
    for secret in {DATABASE_URL, DEMO_PASSWORD, os.getenv("DATABASE_URL", ""), os.getenv("DEMO_PASSWORD", "")}:
        if secret and len(secret) >= 3:
            out = out.replace(secret, "***")
    return out


for d in (DATA_HOME, LOG_DIR, MODELS_DIR):
    d.mkdir(parents=True, exist_ok=True)
