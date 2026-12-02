"""Offline training + evaluation (report Chapters 4 and 6).

Runs the ten-day simulation, trains the fingerprinting and anomaly models exactly as in the
original experiment, evaluates them on test days 8-10, and returns (results, bundle, frames).
The bundle is what the live scorer loads.
"""
import time

import numpy as np
import pandas as pd
from sklearn.decomposition import PCA
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.metrics import (accuracy_score, classification_report, confusion_matrix, f1_score,
                             precision_score, recall_score, roc_auc_score, roc_curve)
from sklearn.neighbors import LocalOutlierFactor
from sklearn.neural_network import MLPRegressor
from sklearn.preprocessing import StandardScaler
from sklearn.svm import OneClassSVM

from .detectors import Bundle, DeviceBaseline, TypeModel, ae_score, dna_distance, fit_dna
from .features import DNA_BLOCK, MODEL_FEATURES, NET_FEATURES, add_ratio, transform
from .simulation import sim

DETECTORS = ["Isolation Forest", "One-Class SVM", "LOF", "Autoencoder", "Device DNA (Mahalanobis)"]
ENSEMBLE = "Ensemble (IF+AE+DNA)"
PROFILE_COLS = ["msg_rate", "payload_mean", "iat_std", "bytes_out", "uniq_dst_ip", "syn_count", "topic_count",
                "out_in_ratio"]


def _dna_blocks(df, X):
    blk = df[["device_id", "device_type", "day", "label"]].copy()
    blk[NET_FEATURES] = X[NET_FEATURES].values
    blk["block"] = df.t // DNA_BLOCK
    g = blk.groupby(["device_id", "block"])
    dna = g[NET_FEATURES].agg(["mean", "std"])
    dna.columns = [f"{a}_{b}" for a, b in dna.columns]
    meta = g[["device_type", "day"]].first()
    meta["attacked"] = g["label"].apply(lambda s: (s != "benign").any())
    return dna.join(meta).reset_index()


def run(log=print):
    t_start = time.time()
    df, devices, episodes = sim.build()
    t_sim = time.time() - t_start
    df = add_ratio(df)
    X = transform(df)
    y = (df.label != "benign").astype(int)
    out = {"n_windows": len(df), "n_devices": len(devices), "sim_seconds": round(t_sim, 2),
           "label_counts": df.label.value_counts().to_dict()}
    types = list(sim.TYPES)

    # ============================ 1. fingerprinting ============================
    log("[1/3] Device DNA fingerprinting ...")
    dna = _dna_blocks(df, X)
    DNAF = [c for c in dna.columns if c.endswith("_mean") or c.endswith("_std")]
    tr, te = dna[dna.day <= 4], dna[dna.day.between(5, 6)]
    t0 = time.time()
    rf_type = RandomForestClassifier(n_estimators=300, random_state=0, n_jobs=-1).fit(tr[DNAF], tr.device_type)
    out["rf_train_s"] = round(time.time() - t0, 2)
    pt = rf_type.predict(te[DNAF])
    rf_dev = RandomForestClassifier(n_estimators=300, random_state=0, n_jobs=-1).fit(tr[DNAF], tr.device_id)
    pdv = rf_dev.predict(te[DNAF])
    out["fp_type_acc"] = accuracy_score(te.device_type, pt)
    out["fp_dev_acc"] = accuracy_score(te.device_id, pdv)
    out["fp_n_train"], out["fp_n_test"] = len(tr), len(te)
    out["fp_type_cm"] = confusion_matrix(te.device_type, pt, labels=types).tolist()
    rep = classification_report(te.device_type, pt, labels=types, output_dict=True)
    out["fp_type_report"] = {k: {m: round(v[m], 4) for m in ["precision", "recall", "f1-score"]}
                             for k, v in rep.items() if k in types}
    te2 = te.assign(pd_=pdv)
    out["fp_dev_acc_by_type"] = {t: round(float((d.pd_ == d.device_id).mean()), 4)
                                 for t, d in te2.groupby("device_type")}
    imp = pd.Series(rf_type.feature_importances_, index=DNAF).sort_values(ascending=False)
    out["fp_importance"] = imp.head(12).round(4).to_dict()
    sc_dna = StandardScaler().fit(tr[DNAF])
    pca = PCA(n_components=2, random_state=0).fit(sc_dna.transform(tr[DNAF]))
    emb = pca.transform(sc_dna.transform(te[DNAF]))
    fig_pca = pd.DataFrame({"pc1": emb[:, 0], "pc2": emb[:, 1], "type": te.device_type.values})
    out["pca_var"] = pca.explained_variance_ratio_.round(4).tolist()
    profile = df[df.day <= 6].groupby("device_type")[PROFILE_COLS].median()

    test_blocks = dna[dna.day >= 7]
    proba = rf_type.predict_proba(test_blocks[DNAF])
    cls = list(rf_type.classes_)
    test_blocks = test_blocks.assign(
        p_claimed=[proba[i, cls.index(t)] for i, t in enumerate(test_blocks.device_type)],
        pred_type=rf_type.predict(test_blocks[DNAF]))
    sp = test_blocks[(test_blocks.device_id == "TH-01") & test_blocks.attacked]
    out["spoof_blocks"] = len(sp)
    out["spoof_pred_types"] = sp.pred_type.value_counts().to_dict()
    out["spoof_mean_p_claimed"] = round(float(sp.p_claimed.mean()), 4)
    ben_blocks = test_blocks[~test_blocks.attacked]
    out["benign_mean_p_claimed"] = round(float(ben_blocks.p_claimed.mean()), 4)
    out["benign_mismatch_rate"] = round(float((ben_blocks.pred_type != ben_blocks.device_type).mean()), 4)

    # ============================ 2. anomaly detection ==========================
    log("[2/3] Training anomaly detectors (autoencoder takes ~30-40 s) ...")
    train_m = (df.day <= 5) & (df.label == "benign")
    val_m = df.day == 6
    test_m = df.day >= 7
    scores = {k: np.zeros(len(df)) for k in DETECTORS}
    fit_time = {k: 0.0 for k in DETECTORS}
    inf_time = {k: 0.0 for k in DETECTORS}
    rng = np.random.default_rng(1)
    type_parts, baselines = {}, {}
    for tname in types:
        tm = df.device_type == tname
        sc = StandardScaler().fit(X.loc[train_m & tm, MODEL_FEATURES])
        Xtr = sc.transform(X.loc[train_m & tm, MODEL_FEATURES])
        Xall = sc.transform(X.loc[tm, MODEL_FEATURES])
        sub = Xtr[rng.choice(len(Xtr), min(6000, len(Xtr)), replace=False)]
        models = {
            "Isolation Forest": IsolationForest(n_estimators=200, max_samples=512, random_state=0, n_jobs=-1),
            "One-Class SVM": OneClassSVM(nu=0.01, gamma="scale"),
            "LOF": LocalOutlierFactor(n_neighbors=35, novelty=True),
            "Autoencoder": MLPRegressor(hidden_layer_sizes=(12, 5, 12), max_iter=200, random_state=0,
                                        early_stopping=True),
        }
        for name, mdl in models.items():
            t0 = time.time()
            if name == "Isolation Forest":
                mdl.fit(Xtr)
            elif name == "Autoencoder":
                mdl.fit(Xtr, Xtr)
            else:
                mdl.fit(sub)
            fit_time[name] += time.time() - t0
            t0 = time.time()
            s = ae_score(mdl, Xall) if name == "Autoencoder" else -mdl.score_samples(Xall)
            inf_time[name] += time.time() - t0
            scores[name][tm.values] = s
        type_parts[tname] = {"scaler": sc, "iforest": models["Isolation Forest"],
                             "autoencoder": models["Autoencoder"]}
        for dev in df.loc[tm, "device_id"].unique():
            dm = df.device_id == dev
            t0 = time.time()
            mu, icov = fit_dna(sc.transform(X.loc[train_m & dm, MODEL_FEATURES]))
            fit_time["Device DNA (Mahalanobis)"] += time.time() - t0
            t0 = time.time()
            scores["Device DNA (Mahalanobis)"][dm.values] = dna_distance(sc.transform(X.loc[dm, MODEL_FEATURES]),
                                                                         mu, icov)
            inf_time["Device DNA (Mahalanobis)"] += time.time() - t0
            baselines[dev] = DeviceBaseline(dev, tname, mu, icov)
        log(f"      {tname:<13} done")

    norm = {t: {} for t in types}

    def znorm(name):
        s = scores[name]
        z = np.zeros_like(s)
        for tname in types:
            tm = (df.device_type == tname).values
            v = s[tm & val_m.values]
            med, iqr = np.median(v), np.percentile(v, 75) - np.percentile(v, 25) + 1e-9
            norm[tname][name] = (float(med), float(iqr))
            z[tm] = (s[tm] - med) / iqr
        return z

    scores[ENSEMBLE] = (znorm("Isolation Forest") + znorm("Autoencoder") + znorm("Device DNA (Mahalanobis)")) / 3
    for k in ("fit", "inf"):
        d = fit_time if k == "fit" else inf_time
        d[ENSEMBLE] = d["Isolation Forest"] + d["Autoencoder"] + d["Device DNA (Mahalanobis)"]

    y_test = y[test_m].values
    res, roc, alerts, thresholds = {}, {}, {}, {t: {} for t in types}
    for name, s in scores.items():
        thr = np.zeros(len(df))
        for tname in types:
            tm = (df.device_type == tname).values
            thr[tm] = np.percentile(s[tm & val_m.values], 99.5)
            thresholds[tname][name] = float(thr[tm][0])
        pred = (s > thr).astype(int)
        st, pt_ = s[test_m.values], pred[test_m.values]
        sm = pd.Series(pred).groupby(df.device_id.values).transform(
            lambda x: x.rolling(3, min_periods=1).sum()) >= 2
        alerts[name] = sm.values
        fpr, tpr, _ = roc_curve(y_test, st)
        keep = np.linspace(0, len(fpr) - 1, 400).astype(int)
        roc[name] = (fpr[keep].tolist(), tpr[keep].tolist())
        res[name] = dict(AUC=roc_auc_score(y_test, st), Precision=precision_score(y_test, pt_),
                         Recall=recall_score(y_test, pt_), F1=f1_score(y_test, pt_),
                         FPR=((pt_ == 1) & (y_test == 0)).sum() / (y_test == 0).sum(),
                         Precision_s=precision_score(y_test, sm.values[test_m.values]),
                         Recall_s=recall_score(y_test, sm.values[test_m.values]),
                         F1_s=f1_score(y_test, sm.values[test_m.values]),
                         fit_s=fit_time[name], infer_us_per_window=inf_time[name] / len(df) * 1e6)
    out["anomaly"] = {k: {m: round(float(v), 4) for m, v in d.items()} for k, d in res.items()}

    ep_rows = []
    for dev, st_, dur, kind, src in episodes:
        m = ((df.device_id == dev) & (df.t >= st_) & (df.t < st_ + dur)).values
        a = alerts[ENSEMBLE][m]
        hits = np.where(a)[0]
        row = dict(device=dev, attack=kind, duration_min=dur, window_recall=round(float(a.mean()), 4),
                   detected=bool(len(hits)), latency_min=int(hits[0]) + 1 if len(hits) else None)
        for name in DETECTORS:
            row[name] = round(float(alerts[name][m].mean()), 4)
        ep_rows.append(row)
    out["episodes"] = ep_rows
    ev = 0
    for dev in df.device_id.unique():
        dm = (df.device_id == dev).values & test_m.values
        a = alerts[ENSEMBLE][dm] & (y.values[dm] == 0)
        ev += int(((a[1:] == 1) & (a[:-1] == 0)).sum() + a[0])
    out["false_alarm_events"] = ev
    out["false_alarms_per_device_day"] = round(ev / (len(devices) * sim.DAYS_TEST), 3)

    # ============================ 3. risk scoring ==============================
    log("[3/3] Risk scoring ...")
    z = scores[ENSEMBLE]
    thr_e = np.array([thresholds[t][ENSEMBLE] for t in df.device_type])
    exceed = 1 / (1 + np.exp(-(z - thr_e) / (0.25 * np.maximum(thr_e, 1))))
    A = pd.Series(exceed).groupby(df.device_id.values).transform(lambda x: x.ewm(alpha=0.3).mean()).values
    probaa = rf_type.predict_proba(dna[DNAF])
    pblk = dna[["device_id", "block"]].assign(M=[1 - probaa[i, cls.index(t)] for i, t in enumerate(dna.device_type)])
    M = df[["device_id"]].assign(block=df.t // DNA_BLOCK).merge(pblk, on=["device_id", "block"], how="left")[
        "M"].fillna(0).values
    C = df.device_type.map({k: v["crit"] for k, v in sim.TYPES.items()}).values
    risk = 100 * np.clip(0.7 * A * (0.6 + 0.4 * C) + 0.3 * M, 0, 1)
    df["risk"], df["ens_score"], df["ens_thr"] = risk, z, thr_e
    lvl = pd.cut(risk, [-1, 30, 60, 80, 101], labels=["Low", "Medium", "High", "Critical"])
    out["risk_levels_test"] = {str(k): int(v) for k, v in pd.Series(lvl[test_m.values]).value_counts().items()}
    out["peak_risk"] = df[test_m].groupby("device_id").risk.max().sort_values(ascending=False).round(1).to_dict()
    ben_test = test_m.values & (y.values == 0)
    out["benign_risk_p99"] = round(float(np.percentile(risk[ben_test], 99)), 2)
    out["attack_risk_median"] = round(float(np.median(risk[test_m.values & (y.values == 1)])), 2)
    out["total_runtime_s"] = round(time.time() - t_start, 1)

    # ============================ bundle for the live system ===================
    type_models = {t: TypeModel(scaler=p["scaler"], iforest=p["iforest"], autoencoder=p["autoencoder"],
                                norm=norm[t], thresholds=thresholds[t], ens_threshold=thresholds[t][ENSEMBLE],
                                criticality=sim.TYPES[t]["crit"])
                   for t, p in type_parts.items()}
    bundle = Bundle(types=type_models, devices=baselines, rf_type=rf_type, rf_device=rf_dev,
                    class_profile={t: profile.loc[t].to_dict() for t in types},
                    meta={"trained_at": time.strftime("%Y-%m-%d %H:%M:%S"), "version": 1,
                          "train_days": "1-6 (detectors), 1-5 (fingerprint)", "val_day": 7,
                          "metrics": {"auc": out["anomaly"][ENSEMBLE]["AUC"], "f1_s": out["anomaly"][ENSEMBLE]["F1_s"],
                                      "fp_type_acc": round(out["fp_type_acc"], 4)}})
    frames = {"roc": roc, "pca": fig_pca, "profile": profile,
              "test": df[test_m][["device_id", "device_type", "t", "hour", "label", "risk", "ens_score", "ens_thr",
                                  "bytes_out", "syn_count", "uniq_dst_ip", "msg_rate", "sensor_mean"]]}
    return out, bundle, frames
