"""Scoring & incident service.

Polls new rows of `feature_windows`, scores them with the trained models (IF + AE + DNA ensemble),
applies the 2-of-3 alert rule, checks identity with a rolling 15-minute Device DNA vector,
computes the 0-100 risk score and maintains the incident log.

    python -m services.scorer
"""
import gc
import logging
import time
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from sqlalchemy import delete, func, insert, select

from dna import config
from dna.db.models import FeatureWindow, Fingerprint, Incident, RiskScore
from dna.db.session import engine, session_scope
from dna.detectors import Bundle, DeviceBaseline
from dna.features import DNA_BLOCK, NET_FEATURES, transform
from dna.risk import alert_rule, ewma_step, exceedance, level, risk_score

log = logging.getLogger("scorer")
IDENTITY_ALERT = 0.8     # fingerprint mismatch that, if sustained, counts as an alert on its own
IDENTITY_PERSIST = 5     # consecutive windows of mismatch needed (lock/bulb confusion is brief)
MIN_DNA_WINDOWS = DNA_BLOCK  # full 15-minute window before the identity check is trusted

REC = {
    "scan": ("Network scanning (Mirai-like)",
             "Isolate the device (VLAN / broker ACL), reset default credentials and re-flash the firmware."),
    "ddos": ("SYN / DDoS flood originating from device",
             "Rate-limit or quarantine the device at the gateway; it is likely part of a botnet."),
    "flood": ("MQTT message flooding / topic abuse",
              "Restrict the client's publish ACL to its own topics and rate-limit it at the broker."),
    "exfil": ("Possible data exfiltration (new destination + upstream volume)",
              "Block unknown upstream destinations at the gateway and audit what data left the device."),
    "link": ("Connectivity fault (intermittent link / reconnect storm)",
             "Check power, Wi-Fi signal and the device's network path."),
    "stuck": ("Stuck or frozen sensor",
              "Schedule maintenance: the sensor keeps reporting a constant value."),
    "value": ("Implausible sensor values (false data injection / drift)",
              "Cross-check with neighbouring sensors; recalibrate or investigate tampering."),
    "other": ("Behavioural deviation",
              "Inspect the device's recent behaviour against its baseline."),
}


def diagnose(top, mismatch, predicted, claimed):
    """Rule-based explanation of an alert from the most deviating features (z vs device baseline).
    Checked in order: strong network signatures first (a compromised lock that exfiltrates data also
    starts to 'look like' a camera), then identity, then link faults, then sensor-value problems."""
    z = {f["feature"]: f["z"] for f in top}
    g = lambda f: z.get(f, 0.0)  # noqa: E731
    if g("failed_conn") >= 8 and g("uniq_dst_ip") >= 8:
        return REC["scan"]
    if g("syn_count") >= 8 and g("failed_conn") < 3 and g("msg_rate") > -3:
        return REC["ddos"]
    if g("topic_count") >= 8 or g("msg_rate") >= 8:
        return REC["flood"]
    if g("uniq_dst_port") >= 3 or g("bytes_out") >= 8 or g("out_in_ratio") >= 8:
        return REC["exfil"]
    if g("failed_conn") >= 3:
        return REC["link"]
    if mismatch >= IDENTITY_ALERT and predicted != claimed:
        return (f"Identity mismatch: behaves like {predicted}",
                "Possible spoofed / cloned identity. Verify the physical device and revoke its credentials.")
    if abs(g("sensor_mean")) >= 3:
        return REC["value"]
    if g("sensor_std") <= -2 or g("payload_std") <= -2:
        return REC["stuck"]
    if g("iat_std") >= 5 or g("msg_rate") <= -3:
        return REC["link"]
    if abs(g("sensor_std")) >= 3:
        return REC["value"]
    return REC["other"]


class DeviceState:
    def __init__(self):
        self.flags = deque(maxlen=3)
        self.A = None
        self.net = deque(maxlen=DNA_BLOCK)
        self.incident_id = None
        self.quiet = 0
        self.truth = Counter()
        self.peak = 0.0
        self.mismatch_run = 0


class Scorer:
    def __init__(self):
        self.bundle = Bundle.load()
        self.fp_version = None
        self.reload_baselines()
        self.state = defaultdict(DeviceState)
        self.crit = {t: m.criticality for t, m in self.bundle.types.items()}
        with session_scope() as s:
            self.last_id = s.scalar(select(func.max(RiskScore.window_id))) or 0
            for inc in s.scalars(select(Incident).where(Incident.status != "resolved")):
                st = self.state[inc.device_id]
                st.incident_id, st.peak = inc.id, inc.peak_risk
        gc.collect()
        log.info("Scorer ready (model v%s, resuming after window id %d)", self.bundle.meta.get("version"), self.last_id)

    def reload_baselines(self):
        with session_scope() as s:
            ver = s.scalar(select(func.max(Fingerprint.id)))
            if ver == self.fp_version:
                return
            for fp in s.scalars(select(Fingerprint).where(Fingerprint.active)):
                old = self.bundle.devices[fp.device_id]
                self.bundle.devices[fp.device_id] = DeviceBaseline(fp.device_id, old.device_type, np.array(fp.mu),
                                                                   np.array(fp.icov), fp.model_version)
        if self.fp_version is not None:
            log.warning("Device baselines reloaded (fingerprint id %s)", ver)
        self.fp_version = ver

    def step(self, limit=5000):
        q = select(FeatureWindow).where(FeatureWindow.id > self.last_id).order_by(FeatureWindow.id).limit(limit)
        df = pd.read_sql(q, engine())
        if df.empty:
            return 0
        types = {d: b.device_type for d, b in self.bundle.devices.items()}
        df["device_type"] = df.device_id.map(types)
        X = transform(df)
        z = np.zeros(len(df))
        raw = {k: np.zeros(len(df)) for k in ("if", "ae", "dna")}
        Xs = np.zeros((len(df), X.shape[1]))
        for tname, idx in df.groupby("device_type").groups.items():
            ii = df.index.get_indexer(idx)
            r, zz, xs = self.bundle.score_windows(tname, df.device_id.values[ii], X.values[ii])
            z[ii], Xs[ii] = zz, xs
            raw["if"][ii], raw["ae"][ii] = r["Isolation Forest"], r["Autoencoder"]
            raw["dna"][ii] = r["Device DNA (Mahalanobis)"]
        thr = df.device_type.map({t: m.ens_threshold for t, m in self.bundle.types.items()}).values

        # rolling identity vectors (needs per-device order)
        dna_rows, dna_idx = [], []
        Xnet = X[NET_FEATURES].values
        for i, dev in enumerate(df.device_id.values):
            st = self.state[dev]
            st.net.append(Xnet[i])
            if len(st.net) >= MIN_DNA_WINDOWS:
                a = np.array(st.net)
                dna_rows.append(np.column_stack([a.mean(0), a.std(0, ddof=1)]).ravel())
                dna_idx.append(i)
        p_claimed = np.ones(len(df))
        pred = df.device_type.values.copy()
        if dna_rows:
            names = list(self.bundle.rf_type.feature_names_in_)
            p, pr, _ = self.bundle.identity(pd.DataFrame(dna_rows, columns=names), df.device_type.values[dna_idx])
            p_claimed[dna_idx], pred[dna_idx] = p, pr
        M = 1 - p_claimed

        e = exceedance(z, thr)
        out, now = [], datetime.now(timezone.utc)
        for i, row in enumerate(df.itertuples(index=False)):
            st = self.state[row.device_id]
            anomalous = bool(z[i] > thr[i])
            st.flags.append(anomalous)
            st.mismatch_run = st.mismatch_run + 1 if M[i] >= IDENTITY_ALERT else 0
            alert = bool(alert_rule(list(st.flags))[-1]) or st.mismatch_run >= IDENTITY_PERSIST
            st.A = ewma_step(st.A, e[i])
            r = float(risk_score(st.A, M[i], self.crit[row.device_type]))
            lv = level(r)
            out.append(dict(window_id=row.id, device_id=row.device_id, ts=row.ts, sim_t=row.sim_t,
                            ensemble_score=float(z[i]), threshold=float(thr[i]), score_if=float(raw["if"][i]),
                            score_ae=float(raw["ae"][i]), score_dna=float(raw["dna"][i]), anomalous=anomalous,
                            alert=alert, p_claimed=float(p_claimed[i]), predicted_type=str(pred[i]),
                            mismatch=float(M[i]), risk=r, level=lv))
            try:
                self.track_incident(st, row, alert, r, lv, Xs[i], M[i], str(pred[i]), now)
            except Exception:  # an incident-log problem must never stall scoring
                log.exception("incident tracking failed for %s (window %s)", row.device_id, row.id)
        with session_scope() as s:
            s.execute(insert(RiskScore), out)
        self.last_id = int(df.id.max())
        return len(df)

    def track_incident(self, st, row, alert, r, lv, xs, mismatch, pred, now):
        if alert:
            st.quiet = 0
            if row.truth_label != "benign":
                st.truth[row.truth_label] += 1
            with session_scope() as s:
                inc = s.get(Incident, st.incident_id) if st.incident_id else None
                if inc is None or inc.status == "resolved":
                    top = self.bundle.top_features(row.device_id, xs, k=5)
                    cause, rec = diagnose(top, mismatch, pred, row.device_type)
                    inc = Incident(device_id=row.device_id, start_ts=row.ts, start_sim_t=row.sim_t,
                                   last_sim_t=row.sim_t, peak_risk=r, level=lv, top_features=top,
                                   suspected_cause=cause, recommendation=rec, window_count=1, status="open",
                                   truth_label=row.truth_label)
                    s.add(inc)
                    s.flush()
                    st.incident_id, st.peak = inc.id, r
                    log.warning("INCIDENT #%d opened: %s  risk %.1f (%s)  cause: %s", inc.id, row.device_id, r, lv,
                                cause)
                else:
                    inc.window_count += 1
                    inc.last_sim_t = row.sim_t
                    if r > inc.peak_risk:
                        inc.peak_risk = r
                        inc.level = lv
                        top = self.bundle.top_features(row.device_id, xs, k=5)
                        inc.top_features = top
                        cause, rec = diagnose(top, mismatch, pred, row.device_type)
                        inc.suspected_cause, inc.recommendation = cause, rec
                    if st.truth:
                        inc.truth_label = st.truth.most_common(1)[0][0]
        elif st.incident_id:
            st.quiet += 1
            with session_scope() as s:
                inc = s.get(Incident, st.incident_id)
                if inc is not None and inc.status != "resolved" and r > inc.peak_risk:
                    inc.peak_risk, inc.level = r, lv
                if st.quiet >= config.INCIDENT_CLOSE_AFTER and inc is not None:
                    if inc.status != "resolved":
                        inc.status, inc.end_ts = "resolved", now
                        log.info("INCIDENT #%d resolved (%s, %d windows)", inc.id, inc.device_id, inc.window_count)
                    st.incident_id, st.truth = None, Counter()


def prune(hours: float):
    """Delete windows and scores older than the retention window (keeps hosted databases small).
    Incidents, devices and fingerprints are never pruned."""
    keep = int(hours * 60 * 24)          # 24 devices x 60 windows per simulated hour
    with session_scope() as s:
        top = s.scalar(select(func.max(FeatureWindow.id))) or 0
        n1 = s.execute(delete(FeatureWindow).where(FeatureWindow.id < top - keep)).rowcount
        top_r = s.scalar(select(func.max(RiskScore.id))) or 0
        n2 = s.execute(delete(RiskScore).where(RiskScore.id < top_r - keep)).rowcount
    if n1 or n2:
        log.info("retention: pruned %d windows and %d scores older than %g h", n1, n2, hours)


def main():
    sc = Scorer()
    n_total, t_last, polls = 0, time.time(), 0
    while True:
        try:
            n = sc.step()
            n_total += n
            polls += 1
            if polls % 30 == 0:
                sc.reload_baselines()
            if config.RETENTION_HOURS and polls % 300 == 0:
                prune(config.RETENTION_HOURS)
            if time.time() - t_last > 60:
                log.info("windows scored: %d", n_total)
                t_last = time.time()
            if n == 0:
                time.sleep(0.5)
        except Exception:
            log.exception("scoring step failed; retrying")
            time.sleep(2)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [scorer] %(message)s")
    logging.getLogger("pgserver").setLevel(logging.WARNING)
    try:
        main()
    except KeyboardInterrupt:
        pass
