"""End-to-end test of collector-format windows -> scorer -> REST API, on a temporary SQLite DB."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert

from dna import config
from dna.db.models import FeatureWindow
from dna.db.session import session_scope
from dna.features import RAW_FEATURES, add_ratio
from dna.simulation import sim

pytestmark = pytest.mark.skipif(not (config.MODELS_DIR / "dna_bundle.joblib").exists(),
                                reason="run `python -m scripts.train` first")
DEVICES = ["CAM-02", "TH-01", "LK-02"]
T0 = 7 * 1440 + 9 * 60        # test day 8, 09:00 (CAM-02 Mirai scan starts 09:10)
N = 260                        # windows per device


@pytest.fixture(scope="module")
def client():
    from scripts import init_db
    init_db.main(reset=True)
    df, _, _ = sim.build()
    df = add_ratio(df)
    part = df[df.device_id.isin(DEVICES) & (df.t >= T0) & (df.t < T0 + N)].sort_values(["t", "device_id"])
    base = datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc)
    rows = [dict({f: float(getattr(r, f)) for f in RAW_FEATURES}, device_id=r.device_id, sim_t=int(r.t),
                 ts=base + timedelta(minutes=int(r.t - T0)), hour=float(r.hour), observed_msgs=int(round(r.msg_rate)),
                 truth_label=r.label) for r in part.itertuples()]
    with session_scope() as s:
        s.execute(insert(FeatureWindow), rows)
    from services.scorer import Scorer
    sc = Scorer()
    while sc.step(limit=300):
        pass
    from api.main import app
    with TestClient(app) as c:
        yield c


def test_health(client):
    h = client.get("/health").json()
    assert h["api"] == "ok" and h["scorer_lag_windows"] == 0


def test_devices_listing(client):
    devs = client.get("/devices").json()
    assert len(devs) == 24
    scored = {d["device_id"]: d for d in devs if d["risk"] is not None}
    assert set(scored) == set(DEVICES)
    assert all(d["level"] in ("Low", "Medium", "High", "Critical") for d in devs)


def test_mirai_scan_opens_incident(client):
    inc = client.get("/alerts", params={"status": "all", "device_id": "CAM-02"}).json()
    scan = [i for i in inc if i["truth_label"] == "Mirai scan"]
    assert scan, "the Mirai scan on CAM-02 should open an incident"
    i = scan[0]
    assert i["start_sim_t"] - (T0 + 10) <= 2                 # detected within 2 minutes of onset
    assert i["level"] in ("High", "Critical") or i["peak_risk"] >= 55
    assert i["suspected_cause"].startswith("Network scanning")


def test_alert_filter_and_ack(client):
    high = client.get("/alerts", params={"status": "all", "level": "High"}).json()
    assert all(i["level"] in ("High", "Critical") for i in high)
    iid = client.get("/alerts", params={"status": "all"}).json()[0]["id"]
    r = client.post(f"/alerts/{iid}/ack", json={"action": "ack", "note": "checked by operator"}).json()
    assert r["status"] == "acknowledged" and r["note"] == "checked by operator"
    assert client.post(f"/alerts/{iid}/ack", json={"action": "close"}).json()["status"] == "resolved"
    assert client.post("/alerts/999999/ack", json={"action": "ack"}).status_code == 404


def test_risk_series_and_fingerprint(client):
    series = client.get("/devices/CAM-02/risk", params={"limit": 50}).json()
    assert len(series) == 50 and series[0]["sim_t"] < series[-1]["sim_t"]
    fp = client.get("/devices/TH-01/fingerprint").json()
    assert fp["device_type"] == "TempHumidity" and len(fp["baseline_standardised"]) == 17
    assert 0 <= fp["identity_consistency"] <= 1
    assert client.get("/devices/NOPE-01/fingerprint").status_code == 404


def test_retrain_creates_new_baseline_version(client):
    r = client.post("/models/retrain", json={"device_id": "TH-01", "windows": 250})
    assert r.status_code == 200, r.text
    assert r.json()["retrained"][0]["model_version"] == 2
    fp = client.get("/devices/TH-01/fingerprint").json()
    assert fp["model_version"] == 2 and fp["history"][0]["active"] and not fp["history"][1]["active"]


def test_fleet_views(client):
    hm = client.get("/fleet/heatmap", params={"minutes": 240, "bucket": 30}).json()
    assert set(DEVICES) <= set(hm["devices"]) and len(hm["z"]) == len(hm["devices"])
    tl = client.get("/fleet/timeline", params={"minutes": 30}).json()
    assert tl and {"anomalous", "alerts", "max_risk"} <= set(tl[0])


def test_demo_key_protects_writes(client, monkeypatch):
    monkeypatch.setattr(config, "DEMO_PASSWORD", "s3cret-demo")
    assert client.get("/config").json()["read_only"] is True
    assert client.get("/devices").status_code == 200                      # reads stay public
    iid = client.get("/alerts", params={"status": "all"}).json()[0]["id"]
    assert client.post(f"/alerts/{iid}/ack", json={"action": "ack"}).status_code == 401
    assert client.post(f"/alerts/{iid}/ack", json={"action": "ack"}, headers={"X-Demo-Key": "wrong"}).status_code == 401
    r = client.post(f"/alerts/{iid}/ack", json={"action": "ack"}, headers={"X-Demo-Key": "s3cret-demo"})
    assert r.status_code == 200
    assert client.post("/attacks", json={"device_id": "CAM-01", "kind": "Mirai scan", "minutes": 10}).status_code == 401
    assert client.post("/models/retrain", json={"device_id": "TH-01"}).status_code == 401
    monkeypatch.setattr(config, "DEMO_PASSWORD", "")
    assert client.get("/config").json()["read_only"] is False


def test_postgres_url_normalised(monkeypatch):
    from dna.db import session
    monkeypatch.setattr(config, "DATABASE_URL", "postgres://u:p@aws-0-ap-south-1.pooler.supabase.com:5432/postgres")
    assert session.database_url() == "postgresql+psycopg://u:p@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"


def test_events_feed(client):
    ev = client.get("/events", params={"limit": 30}).json()
    assert ev, "the Mirai scan should produce events"
    assert {"kind", "ts", "sim_t", "device_id", "text"} <= set(ev[0])
    assert any(e["kind"] == "incident" and e["device_id"] == "CAM-02" for e in ev)
    ts = [e["ts"] for e in ev]
    assert ts == sorted(ts, reverse=True), "events must be newest first"


def test_evaluation_and_dashboard(client):
    ev = client.get("/evaluation").json()
    assert ev["anomaly"]["Ensemble (IF+AE+DNA)"]["F1_s"] > 0.9
    assert client.get("/").status_code == 200
    assert client.post("/attacks", json={"device_id": "CAM-01", "kind": "Bogus", "minutes": 10}).status_code == 422


def test_port_resolution_and_secret_redaction(monkeypatch):
    monkeypatch.delenv("API_PORT", raising=False)
    monkeypatch.delenv("PORT", raising=False)
    assert config.resolve_api_port() == 8000
    monkeypatch.setenv("PORT", "10000")
    assert config.resolve_api_port() == 10000
    monkeypatch.setenv("API_PORT", "9001")
    assert config.resolve_api_port() == 9001
    monkeypatch.setenv("API_PORT", "")
    monkeypatch.setenv("PORT", "")
    assert config.resolve_api_port() == 8000

    monkeypatch.setenv("DATABASE_URL", "postgresql://postgres.proj:Sup3rSecret!@aws-0.pooler.supabase.com:5432/postgres")
    monkeypatch.setenv("DEMO_PASSWORD", "demo-pass-99")
    msg = ("Failed connecting to postgresql+psycopg://postgres.proj:Sup3rSecret!@aws-0.pooler.supabase.com:5432/postgres "
           "with DEMO_PASSWORD=demo-pass-99 and raw postgresql://postgres.proj:Sup3rSecret!@aws-0.pooler.supabase.com:5432/postgres")
    redacted = config.redact_secrets(msg)
    assert "Sup3rSecret!" not in redacted
    assert "demo-pass-99" not in redacted
    assert "aws-0.pooler.supabase.com" in redacted


def test_run_all_forwards_api_errors_without_credentials(tmp_path, monkeypatch, capsys):
    from scripts import run_all
    monkeypatch.setattr(config, "LOG_DIR", tmp_path)
    monkeypatch.setenv("DATABASE_URL", "postgres://user:SecretDBPass@db.example.com:5432/postgres")
    monkeypatch.setenv("DEMO_PASSWORD", "SecretDemoKey")
    name, proc = run_all.start("api", [
        "-c",
        "import sys; sys.stderr.write('ERROR connecting postgres://user:SecretDBPass@db.example.com:5432/postgres DEMO_PASSWORD=SecretDemoKey\\n')",
    ])
    assert name == "api"
    proc.wait(timeout=5)
    proc._log_thread.join(timeout=2)
    captured = capsys.readouterr()
    log_text = (tmp_path / "api.log").read_text(encoding="utf-8")
    for output in (captured.err + captured.out, log_text):
        assert "ERROR connecting" in output
        assert "SecretDBPass" not in output
        assert "SecretDemoKey" not in output
