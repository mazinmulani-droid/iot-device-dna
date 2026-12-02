"""IoT Device DNA - REST API (report Table 6) + live dashboard.

    uvicorn api.main:app --port 8000        # docs at http://127.0.0.1:8000/docs
"""
from contextlib import asynccontextmanager
import json
import logging
import secrets
from datetime import datetime, timezone
from functools import lru_cache
from typing import Literal

import numpy as np
import pandas as pd
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from dna import config
from dna.db.models import Device, Fingerprint, Incident
from dna.db.session import engine, get_session, ping
from dna.features import FEATURE_INFO, MODEL_FEATURES, RAW_FEATURES, transform
from dna.risk import LEVEL_ORDER
from dna.simulation import sim

from .live import link

log = logging.getLogger("api")
DASHBOARD_DIR = config.ROOT / "dashboard"


@asynccontextmanager
async def _lifespan(_: FastAPI):
    try:
        engine()          # start / attach to the database once, before requests race for it
    except Exception as e:
        log.error("Database engine initialization failed: %s", config.redact_secrets(str(e)))
        raise
    link.start()
    yield


app = FastAPI(title="IoT Device DNA API",
              description="Behavioural fingerprinting and security anomaly detection for IoT fleets.",
              version="1.0.0",
              lifespan=_lifespan)


@lru_cache
def class_scalers():
    """Per-class feature scalers, extracted once; the rest of the model bundle is freed."""
    import gc
    from dna.detectors import Bundle
    b = Bundle.load()
    out = {t: m.scaler for t, m in b.types.items()}
    del b
    gc.collect()
    return out


@lru_cache
def bundle():
    from dna.detectors import Bundle
    return Bundle.load()


def _df(sql, **params) -> pd.DataFrame:
    with engine().connect() as c:
        return pd.read_sql(text(sql), c, params=params)


def _records(df: pd.DataFrame):
    df = df.replace({np.nan: None})
    for c in df.columns:
        if pd.api.types.is_datetime64_any_dtype(df[c]):
            df[c] = df[c].map(lambda v: v.isoformat() if v is not None and not pd.isna(v) else None)
    return df.to_dict(orient="records")


LATEST_RISK = """
select r.* from risk_scores r
join (select device_id, max(id) mid from risk_scores group by device_id) m on r.id = m.mid
"""



# ----------------------------------------------------------------------------- demo write protection
def require_demo_key(x_demo_key: str | None = Header(None)):
    """When DEMO_PASSWORD is set (public deployments), write actions need the X-Demo-Key header."""
    if config.DEMO_PASSWORD and not secrets.compare_digest(x_demo_key or "", config.DEMO_PASSWORD):
        raise HTTPException(401, "demo key required for this action")


@app.get("/config", tags=["system"])
def client_config():
    """What the dashboard needs to know about this deployment."""
    return {"read_only": bool(config.DEMO_PASSWORD), "seconds_per_window": config.SECONDS_PER_WINDOW,
            "retention_hours": config.RETENTION_HOURS or None}


# ----------------------------------------------------------------------------- schemas
class AckRequest(BaseModel):
    action: Literal["ack", "close", "reopen"] = "ack"
    note: str | None = Field(None, max_length=500)


class RetrainRequest(BaseModel):
    device_id: str = Field(..., description="device id, or 'all'")
    windows: int = Field(1440, ge=200, le=20000, description="recent benign windows to learn from")
    reason: str = Field("approved firmware update", max_length=64)


class AttackRequest(BaseModel):
    device_id: str
    kind: str = Field(..., description="one of " + ", ".join(sim.ATTACK_KINDS))
    minutes: int = Field(30, ge=3, le=600)
    spoof_src: str | None = None


class StopRequest(BaseModel):
    device_id: str | None = None


# ----------------------------------------------------------------------------- system
@app.get("/health", tags=["system"])
def health():
    out = {"api": "ok"}
    try:
        out["database"] = ping().split(",")[0]
        lag = _df("select (select coalesce(max(id),0) from feature_windows) - "
                  "(select coalesce(max(window_id),0) from risk_scores) as lag").lag.iloc[0]
        out["scorer_lag_windows"] = int(lag)
    except Exception as e:  # pragma: no cover
        out["database"] = f"error: {config.redact_secrets(str(e))}"
    s = link.snapshot()
    out["broker"] = "connected" if link.client is not None else "offline"
    out["simulator_online"] = s["simulator_online"]
    out["sim_clock"] = s.get("clock")
    out.update(version_info())
    return out


@lru_cache
def version_info():
    """App version, git build and model training time (read once)."""
    import os
    import subprocess
    sha = (os.getenv("RENDER_GIT_COMMIT") or "")[:7] or None     # set by Render for each deploy
    if sha is None:
        try:
            sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=config.ROOT, capture_output=True,
                                 text=True, timeout=2).stdout.strip() or None
        except Exception:  # git missing / not a repo
            sha = None
    trained = None
    try:
        trained = json.load(open(config.REPORT_DIR / "results.json")).get("trained_at")
    except Exception:
        pass
    if trained is None and (config.MODELS_DIR / "dna_bundle.joblib").exists():
        trained = datetime.fromtimestamp((config.MODELS_DIR / "dna_bundle.joblib").stat().st_mtime).strftime("%Y-%m-%d")
    return {"version": app.version, "build": sha, "model_trained": trained}


@app.get("/stats", tags=["system"])
def stats():
    latest = _df(LATEST_RISK)
    inc = _df("select level, status, count(*) n from incidents group by level, status")
    active = inc[inc.status != "resolved"]
    counts = _df("select (select count(*) from feature_windows) windows, (select count(*) from risk_scores) scored, "
                 "(select count(*) from incidents) incidents_total")
    recent = _df("select count(*) filter (where alert) alerts, count(*) n from risk_scores "
                 "where id > (select coalesce(max(id),0) - 24*60 from risk_scores)")
    s = link.snapshot()
    return {
        "devices": int(_df("select count(*) n from devices").n.iloc[0]),
        "devices_at_risk": int((latest.level.isin(["High", "Critical"])).sum()) if len(latest) else 0,
        "fleet_max_risk": round(float(latest.risk.max()), 1) if len(latest) else 0.0,
        "fleet_mean_risk": round(float(latest.risk.mean()), 1) if len(latest) else 0.0,
        "level_counts": latest.level.value_counts().to_dict() if len(latest) else {},
        "active_incidents": int(active.n.sum()) if len(active) else 0,
        "active_by_level": active.groupby("level").n.sum().to_dict() if len(active) else {},
        "windows": int(counts.windows.iloc[0]), "scored": int(counts.scored.iloc[0]),
        "incidents_total": int(counts.incidents_total.iloc[0]),
        "alert_windows_last_hour": int(recent.alerts.iloc[0] or 0),
        "sim": {k: s.get(k) for k in ("clock", "day", "hour", "k", "seconds_per_window", "simulator_online")},
        "active_attacks": [a for a in s.get("attacks", []) if a.get("active")],
        "model": bundle_meta(),
    }


@lru_cache
def bundle_meta():
    try:
        r = json.load(open(config.REPORT_DIR / "results.json"))
        e = r["anomaly"]["Ensemble (IF+AE+DNA)"]
        return {"auc": e["AUC"], "f1_smoothed": e["F1_s"], "precision_smoothed": e["Precision_s"],
                "recall_smoothed": e["Recall_s"], "fp_type_acc": round(r["fp_type_acc"], 4),
                "episodes_detected": sum(x["detected"] for x in r["episodes"]), "episodes": len(r["episodes"])}
    except FileNotFoundError:
        return {}


# ----------------------------------------------------------------------------- devices
@app.get("/devices", tags=["devices"])
def list_devices(db: Session = Depends(get_session)):
    """Registered devices with their current risk level."""
    devs = pd.DataFrame([dict(device_id=d.device_id, device_type=d.device_type, location=d.location,
                              criticality=d.criticality) for d in db.scalars(select(Device))])
    latest = _df(LATEST_RISK)[["device_id", "ts", "sim_t", "risk", "level", "ensemble_score", "threshold", "alert",
                               "p_claimed", "predicted_type", "mismatch"]]
    open_inc = _df("select device_id, max(id) open_incident from incidents where status <> 'resolved' "
                   "group by device_id")
    out = devs.merge(latest, on="device_id", how="left").merge(open_inc, on="device_id", how="left")
    out = out.rename(columns={"ts": "last_seen"})
    out["level"] = out["level"].fillna("Low")
    order = {t: i for i, t in enumerate(sim.TYPES)}
    out = out.sort_values(["device_type", "device_id"], key=lambda c: c.map(order) if c.name == "device_type" else c)
    return _records(out)


def _device(db, device_id) -> Device:
    d = db.get(Device, device_id)
    if d is None:
        raise HTTPException(404, f"unknown device {device_id}")
    return d


@app.get("/devices/{device_id}/fingerprint", tags=["devices"])
def fingerprint(device_id: str, db: Session = Depends(get_session)):
    """Baseline DNA profile and identity-consistency score."""
    d = _device(db, device_id)
    fp = db.scalars(select(Fingerprint).where(Fingerprint.device_id == device_id, Fingerprint.active)
                    .order_by(Fingerprint.id.desc())).first()
    recent = _df("select * from feature_windows where device_id = :d order by id desc limit 60", d=device_id)
    ident = _df("select p_claimed, predicted_type from risk_scores where device_id = :d order by id desc limit 15",
                d=device_id)
    cols = ["msg_rate", "payload_mean", "iat_std", "bytes_out", "uniq_dst_ip", "syn_count", "topic_count",
            "out_in_ratio"]
    class_profile = bundle_profile(d.device_type)
    live_profile = recent[cols].median().round(4).to_dict() if len(recent) else {}
    history = [dict(version=f.model_version, created_at=f.created_at.isoformat(), reason=f.reason,
                    n_windows=f.n_windows, active=f.active)
               for f in db.scalars(select(Fingerprint).where(Fingerprint.device_id == device_id)
                                   .order_by(Fingerprint.id.desc()).limit(10))]
    baseline = [{"feature": f, "mu": round(float(m), 4), "sd": round(float(s), 4), "description": FEATURE_INFO[f][0]}
                for f, m, s in zip(MODEL_FEATURES, fp.mu,
                                   np.sqrt(np.clip(np.diag(np.linalg.inv(np.array(fp.icov))), 0, None)))] if fp else []
    return {
        "device_id": device_id, "device_type": d.device_type, "location": d.location, "criticality": d.criticality,
        "model_version": fp.model_version if fp else None,
        "identity_consistency": round(float(ident.p_claimed.mean()), 4) if len(ident) else None,
        "predicted_type": ident.predicted_type.mode().iloc[0] if len(ident) else None,
        "profile_features": cols, "class_profile": class_profile, "live_profile": live_profile,
        "baseline_standardised": baseline, "history": history,
    }


def bundle_profile(device_type):
    try:
        prof = pd.read_csv(config.REPORT_DIR / "fig_profile.csv", index_col=0)
        return prof.loc[device_type].round(4).to_dict()
    except (FileNotFoundError, KeyError):
        return bundle().class_profile[device_type]


@app.get("/devices/{device_id}/risk", tags=["devices"])
def device_risk(device_id: str, from_: datetime | None = Query(None, alias="from"), to: datetime | None = None,
                limit: int = Query(240, ge=1, le=20000), db: Session = Depends(get_session)):
    """Risk-score time series for a device (most recent `limit` points in the range)."""
    _device(db, device_id)
    q = ("select ts, sim_t, risk, level, ensemble_score, threshold, anomalous, alert, mismatch, p_claimed, "
         "predicted_type from risk_scores where device_id = :d")
    params = {"d": device_id, "n": limit}
    if from_:
        q += " and ts >= :f"
        params["f"] = from_
    if to:
        q += " and ts <= :t"
        params["t"] = to
    df = _df(q + " order by id desc limit :n", **params).iloc[::-1]
    return _records(df)


@app.get("/devices/{device_id}/windows", tags=["devices"])
def device_windows(device_id: str, limit: int = Query(60, ge=1, le=5000), db: Session = Depends(get_session)):
    """Most recent raw feature windows of a device."""
    _device(db, device_id)
    df = _df("select * from feature_windows where device_id = :d order by id desc limit :n", d=device_id, n=limit)
    return _records(df.iloc[::-1])


# ----------------------------------------------------------------------------- alerts
@app.get("/alerts", tags=["alerts"])
def alerts(level: Literal["Low", "Medium", "High", "Critical"] | None = None,
           status: Literal["active", "open", "acknowledged", "resolved", "all"] = "active",
           device_id: str | None = None, limit: int = Query(100, ge=1, le=1000)):
    """Incidents, filtered by minimum severity and status (active = open or acknowledged)."""
    df = _df("select i.*, d.device_type, d.location from incidents i join devices d using (device_id) "
             "order by i.id desc limit 5000")
    if status == "active":
        df = df[df.status != "resolved"]
    elif status != "all":
        df = df[df.status == status]
    if level:
        df = df[df.level.map(LEVEL_ORDER) >= LEVEL_ORDER[level]]
    if device_id:
        df = df[df.device_id == device_id]
    return _records(df.head(limit))


@app.post("/alerts/{incident_id}/ack", tags=["alerts"])
def ack_alert(incident_id: int, body: AckRequest = AckRequest(), db: Session = Depends(get_session), _: None = Depends(require_demo_key)):
    """Acknowledge, close or reopen an incident."""
    inc = db.get(Incident, incident_id)
    if inc is None:
        raise HTTPException(404, "incident not found")
    if body.action == "ack":
        inc.status = "acknowledged"
    elif body.action == "close":
        inc.status, inc.end_ts = "resolved", inc.end_ts or datetime.now(timezone.utc)
    else:
        inc.status, inc.end_ts = "open", None
    if body.note:
        inc.note = body.note
    db.commit()
    return {"id": inc.id, "status": inc.status, "note": inc.note}


# ----------------------------------------------------------------------------- models
@app.post("/models/retrain", tags=["models"])
def retrain(body: RetrainRequest, db: Session = Depends(get_session), _: None = Depends(require_demo_key)):
    """Re-learn Device DNA baselines from recent benign windows (after an approved firmware update)."""
    from dna.detectors import fit_dna
    devices = [d.device_id for d in db.scalars(select(Device))] if body.device_id == "all" else [body.device_id]
    scalers = class_scalers()
    results = []
    for dev in devices:
        d = _device(db, dev)
        df = _df("select f.*, coalesce(r.alert, false) alert from feature_windows f "
                 "left join risk_scores r on r.window_id = f.id where f.device_id = :d "
                 "order by f.id desc limit :n", d=dev, n=body.windows)
        df = df[~df.alert.astype(bool)]
        if len(df) < 200:
            raise HTTPException(409, f"{dev}: only {len(df)} benign windows available (need 200)")
        Xs = scalers[d.device_type].transform(transform(df))
        mu, icov = fit_dna(Xs)
        ver = (db.scalar(select(func.max(Fingerprint.model_version)).where(Fingerprint.device_id == dev)) or 0) + 1
        db.execute(update(Fingerprint).where(Fingerprint.device_id == dev).values(active=False))
        db.add(Fingerprint(device_id=dev, model_version=ver, mu=mu.tolist(), icov=icov.tolist(),
                           profile=df[RAW_FEATURES].median().round(4).to_dict(), n_windows=len(df),
                           reason=body.reason, active=True))
        results.append({"device_id": dev, "model_version": ver, "n_windows": len(df)})
    db.commit()
    return {"retrained": results, "note": "the scorer reloads baselines within ~30 polls"}


# ----------------------------------------------------------------------------- fleet views
@app.get("/fleet/heatmap", tags=["fleet"])
def heatmap(minutes: int = Query(180, ge=10, le=4320), bucket: int = Query(10, ge=1, le=120)):
    """Peak risk per device per `bucket` simulated minutes over the last `minutes`."""
    df = _df("select id, device_id, sim_t, risk from risk_scores where id > "
             "(select coalesce(max(id),0) - :n from risk_scores)", n=minutes * 24)
    if df.empty:
        return {"devices": [], "buckets": [], "z": []}
    df["b"] = (df.sim_t // bucket) * bucket
    pv = df.pivot_table(index="device_id", columns="b", values="risk", aggfunc="max")
    pv = pv[df.groupby("b").id.max().sort_values().index]   # arrival order (the sim clock can restart/loop)
    order = [d for t in sim.TYPES for d in sorted(pv.index) if d.startswith(sim.PREFIX[t] + "-")]
    pv = pv.reindex(order)
    labels = [f"D{b // 1440 + 1} {(b % 1440) // 60:02d}:{b % 60:02d}" for b in pv.columns]
    return {"devices": list(pv.index), "buckets": labels,
            "z": [[None if pd.isna(v) else round(float(v), 1) for v in row] for row in pv.values]}


@app.get("/fleet/timeline", tags=["fleet"])
def timeline(minutes: int = Query(90, ge=5, le=1440)):
    """Per-minute fleet summary: anomalous windows, alerts and peak risk."""
    df = _df("select sim_t, count(*) filter (where anomalous) anomalous, count(*) filter (where alert) alerts, "
             "max(risk) max_risk, avg(risk) mean_risk from risk_scores where id > "
             "(select coalesce(max(id),0) - :n from risk_scores) group by sim_t order by max(id)", n=minutes * 24)
    return _records(df.round(2))


@app.get("/events", tags=["fleet"])
def events(limit: int = Query(40, ge=1, le=200), minutes: int = Query(180, ge=10, le=4320)):
    """Recent fleet events, newest first (by wall-clock time): incident lifecycle and risk-level changes."""
    out = []
    lv = _df("select device_id, sim_t, ts, risk, level, prev from ("
             " select device_id, sim_t, ts, risk, level, lag(level) over (partition by device_id order by id) prev"
             " from risk_scores where id > (select coalesce(max(id),0) - :n from risk_scores)) x "
             "where prev is not null and prev <> level order by ts desc limit :lim", n=minutes * 24, lim=limit)
    for r in lv.itertuples():
        up = LEVEL_ORDER[r.level] > LEVEL_ORDER[r.prev]
        out.append({"kind": "level", "ts": pd.Timestamp(r.ts), "sim_t": int(r.sim_t), "device_id": r.device_id,
                    "level": r.level, "direction": "up" if up else "down",
                    "text": f"{r.prev.lower()} -> {r.level.lower()} (risk {r.risk:.1f})"})
    inc = _df("select id, device_id, start_ts, end_ts, updated_at, start_sim_t, last_sim_t, level, peak_risk, status, "
              "suspected_cause from incidents order by id desc limit :lim", lim=limit)
    for r in inc.itertuples():
        base = {"device_id": r.device_id, "level": r.level, "incident_id": int(r.id)}
        out.append(dict(base, kind="incident", ts=pd.Timestamp(r.start_ts), sim_t=int(r.start_sim_t),
                        text=f"incident #{r.id} opened: {r.suspected_cause}"))
        if r.status == "resolved":
            out.append(dict(base, kind="resolved", ts=pd.Timestamp(r.end_ts if r.end_ts is not None else r.updated_at),
                            sim_t=int(r.last_sim_t), text=f"incident #{r.id} resolved (peak {r.peak_risk:.1f})"))
        elif r.status == "acknowledged":
            out.append(dict(base, kind="ack", ts=pd.Timestamp(r.updated_at), sim_t=int(r.last_sim_t),
                            text=f"incident #{r.id} acknowledged"))
    order = {"incident": 0, "level": 1, "ack": 2, "resolved": 3}
    for e in out:
        e["ts"] = e["ts"].tz_localize("UTC") if e["ts"].tzinfo is None else e["ts"].tz_convert("UTC")
    out.sort(key=lambda e: (-e["ts"].value, order[e["kind"]]))
    for e in out:
        e["ts"] = e["ts"].isoformat()
    return out[:limit]


# ----------------------------------------------------------------------------- simulator control
@app.get("/attacks", tags=["simulation"])
def attacks():
    s = link.snapshot()
    return {"kinds": sim.ATTACK_KINDS, "attacks": s.get("attacks", []), "simulator_online": s["simulator_online"]}


@app.post("/attacks", tags=["simulation"])
def launch_attack(body: AttackRequest, _: None = Depends(require_demo_key)):
    """Inject an attack/fault into a live simulated device (demo only)."""
    if body.kind not in sim.ATTACK_KINDS:
        raise HTTPException(422, f"kind must be one of {sim.ATTACK_KINDS}")
    if not link.send("control/attack", body.model_dump()):
        raise HTTPException(503, "MQTT broker / simulator not reachable")
    return {"sent": True, **body.model_dump()}


@app.post("/attacks/stop", tags=["simulation"])
def stop_attack(body: StopRequest = StopRequest(), _: None = Depends(require_demo_key)):
    if not link.send("control/stop", body.model_dump()):
        raise HTTPException(503, "MQTT broker / simulator not reachable")
    return {"sent": True, **body.model_dump()}


@app.get("/evaluation", tags=["system"])
def evaluation():
    """Offline evaluation results (report Chapter 6) produced by scripts/train.py."""
    try:
        return json.load(open(config.REPORT_DIR / "results.json"))
    except FileNotFoundError:
        raise HTTPException(404, "run `python -m scripts.train` first")


@app.get("/evaluation/roc", tags=["system"])
def evaluation_roc():
    """ROC curves of all detectors on the offline test set."""
    try:
        return json.load(open(config.REPORT_DIR / "fig_roc.json"))
    except FileNotFoundError:
        raise HTTPException(404, "run `python -m scripts.train` first")


# ----------------------------------------------------------------------------- dashboard
if DASHBOARD_DIR.exists():
    app.mount("/static", StaticFiles(directory=DASHBOARD_DIR), name="static")


@app.get("/", include_in_schema=False)
def root():
    index = DASHBOARD_DIR / "index.html"
    return FileResponse(index) if index.exists() else RedirectResponse("/docs")


