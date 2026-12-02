"""Regenerate the report figures (PNG, 220 dpi) from data/ produced by scripts/train.py.

    python -m scripts.figures          # writes data/figures/f*.png
"""
import json
import os

import matplotlib
import numpy as np
import pandas as pd

from dna import config
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Patch
from matplotlib.colors import LinearSegmentedColormap
from dna.simulation import sim

os.chdir(config.REPORT_DIR)
os.makedirs("figures", exist_ok=True)

R = json.load(open("results.json"))
INK, INK2, GRID = "#191919", "#666666", "#e7e7e7"
CAT = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
BLUE = LinearSegmentedColormap.from_list("b", ["#f4f9ff", "#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e"])
STATUS = {"Low": "#0aac23", "Medium": "#fbb315", "High": "#f18a59", "Critical": "#dc3c3d"}
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9, "axes.edgecolor": "#bbbbbb",
                     "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2, "axes.titlesize": 10,
                     "axes.titlecolor": INK, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "legend.frameon": False,
                     "savefig.dpi": 220, "savefig.bbox": "tight"})
TYPES = list(sim.TYPES)

# F1 IoT growth
fig, ax = plt.subplots(figsize=(6.2, 2.6))
yrs = ["2021", "2022", "2024", "2025", "2030 (F)"]
val = [12.3, 14.4, 18.5, 21.1, 39.0]
b = ax.bar(yrs, val, color=["#257de0"] * 4 + ["#84b9f3"], width=0.55, zorder=3)
for r, v in zip(b, val):
    ax.text(r.get_x() + r.get_width() / 2, v + 0.8, f"{v:.1f} B", ha="center", color=INK, fontsize=8.5)
ax.set_ylabel("Connected IoT devices (billion)"); ax.set_ylim(0, 45); ax.grid(axis="x", visible=False)
ax.set_title("Global connected IoT devices (source: IoT Analytics, 2025)", loc="left")
plt.savefig("figures/f1_growth.png"); plt.close()

# F2 Architecture
fig, ax = plt.subplots(figsize=(7.2, 3.9)); ax.set_xlim(0, 100); ax.set_ylim(0, 56); ax.axis("off")
def box(x, y, w, h, title, sub, fc, ec):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.4,rounding_size=1.2", fc=fc, ec=ec, lw=1.2))
    ax.text(x + w / 2, y + h - 2.6, title, ha="center", va="top", fontsize=8.6, weight="bold", color=INK)
    ax.text(x + w / 2, y + h - 6.4, sub, ha="center", va="top", fontsize=7, color=INK2, linespacing=1.35)
def arrow(x1, y1, x2, y2):
    ax.annotate("", (x2, y2), (x1, y1), arrowprops=dict(arrowstyle="-|>", color="#555", lw=1.1))
box(1, 30, 16, 24, "IoT Devices", "24 simulated\ndevices, 6 classes\nTH · SP · CAM\nLK · BL · MS\n(paho-mqtt)", "#eef5fe", "#257de0")
box(21.5, 36, 20, 18, "MQTT Broker", "amqtt / Mosquitto\nport 1883\ncampus/<type>/<id>", "#fff2ea", "#f47230")
box(21.5, 13, 20, 18, "Collector &\nFeature Extractor", "\n1-min windows\n17 features/window\nlog-scaling", "#fff2ea", "#f47230")
box(46, 36, 23, 18, "Device DNA Engine", "15-min behaviour vectors\nRandom-Forest identifier\nper-device baseline (μ, Σ)", "#e8f8f3", "#00b894")
box(46, 13, 23, 18, "Anomaly Detection", "IF · Autoencoder · DNA\nOC-SVM · LOF (baselines)\nensemble score\n2-of-3 alert rule", "#e8f8f3", "#00b894")
box(73.5, 36, 25.5, 18, "Risk Scoring & Alerts", "EWMA anomaly evidence\n+ fingerprint mismatch\n+ device criticality\n→ score 0-100", "#f3f0fd", "#6a4ce2")
box(73.5, 13, 25.5, 18, "FastAPI Backend", "REST: /devices /risk\n/alerts /fingerprint\nPostgreSQL storage", "#f3f0fd", "#6a4ce2")
box(30, 0.5, 62, 8.5, "Web Dashboard (FastAPI + Plotly.js)", "fleet risk heat-map · device timelines · incident log", "#f6f6f6", "#888888")
arrow(17.4, 44, 21.1, 45); arrow(31.5, 35.6, 31.5, 31.4); arrow(41.9, 22, 45.6, 22); arrow(41.9, 27, 45.6, 40)
arrow(69.4, 45, 73.1, 45); arrow(69.4, 24, 73.1, 39); arrow(86, 35.6, 86, 31.4); arrow(80, 12.6, 70, 9.4)
ax.text(9, 25, "telemetry\npublish (QoS 1)", ha="center", fontsize=6.8, color=INK2)
plt.savefig("figures/f2_arch.png"); plt.close()

# F3 Device DNA heatmap (normalised medians)
prof = pd.read_csv("fig_profile.csv", index_col=0).loc[TYPES]
lab = {"msg_rate": "Msg\nrate", "payload_mean": "Payload\nsize (B)", "iat_std": "Timing\njitter (s)", "bytes_out": "Bytes\nout",
       "uniq_dst_ip": "Dest.\nIPs", "syn_count": "SYN\ncount", "topic_count": "MQTT\ntopics", "out_in_ratio": "log Out/In\nratio"}
pn = prof.copy()
pn["bytes_out"] = np.log10(pn["bytes_out"])
pn = (pn - pn.min()) / (pn.max() - pn.min() + 1e-9)
fig, ax = plt.subplots(figsize=(6.6, 2.7))
im = ax.imshow(pn.values, cmap=BLUE, aspect="auto", vmin=0, vmax=1)
ax.set_xticks(range(len(pn.columns))); ax.set_xticklabels([lab[c] for c in pn.columns], rotation=0, fontsize=7.5)
ax.set_yticks(range(len(TYPES))); ax.set_yticklabels(TYPES, fontsize=8); ax.grid(False)
for i in range(pn.shape[0]):
    for j in range(pn.shape[1]):
        v = prof.values[i, j]
        s = f"{v/1e6:.1f}M" if v > 1e5 else (f"{v:.0f}" if v >= 10 else f"{v:.2f}")
        ax.text(j, i, s, ha="center", va="center", fontsize=6.8, color="white" if pn.values[i, j] > 0.55 else INK)
cb = plt.colorbar(im, ax=ax, fraction=0.03, pad=0.02); cb.set_label("normalised", fontsize=7); cb.ax.tick_params(labelsize=6.5)
ax.set_title("Median behavioural profile per device class (cell text = raw median per 1-min window)", loc="left", fontsize=9)
plt.savefig("figures/f3_dna.png"); plt.close()

# F4 PCA + F5 confusion matrix side by side
pca = pd.read_csv("fig_pca.csv")
fig, axs = plt.subplots(1, 2, figsize=(7.4, 3.1), gridspec_kw=dict(width_ratios=[1.05, 1]))
ax = axs[0]; mk = ["o", "s", "^", "D", "v", "P"]
for i, t in enumerate(TYPES):
    d = pca[pca.type == t].sample(400, random_state=0)
    ax.scatter(d.pc1, d.pc2, s=9, c=CAT[i], marker=mk[i], alpha=0.75, label=t, edgecolors="white", linewidths=0.2, zorder=3)
ax.set_xlabel(f"PC1 ({R['pca_var'][0]*100:.1f}% var.)"); ax.set_ylabel(f"PC2 ({R['pca_var'][1]*100:.1f}% var.)")
ax.legend(fontsize=6.5, markerscale=1.3, loc="best", handletextpad=0.2)
ax.set_title("(a) PCA projection of 15-min DNA vectors", loc="left", fontsize=9)
ax = axs[1]; cm = np.array(R["fp_type_cm"]); cmn = cm / cm.sum(1, keepdims=True)
ax.imshow(cmn, cmap=BLUE, vmin=0, vmax=1); ax.grid(False)
short = ["TH", "SP", "CAM", "LK", "BL", "MS"]
ax.set_xticks(range(6)); ax.set_xticklabels(short, fontsize=7.5); ax.set_yticks(range(6)); ax.set_yticklabels(short, fontsize=7.5)
for i in range(6):
    for j in range(6):
        if cm[i, j]:
            ax.text(j, i, cm[i, j], ha="center", va="center", fontsize=7, color="white" if cmn[i, j] > .5 else INK)
ax.set_xlabel("Predicted class"); ax.set_ylabel("True class")
ax.set_title(f"(b) Confusion matrix (acc. {R['fp_type_acc']*100:.2f}%)", loc="left", fontsize=9)
plt.tight_layout(); plt.savefig("figures/f4_fp.png"); plt.close()

# F6 feature importance
imp = pd.Series(R["fp_importance"]).sort_values()
fig, ax = plt.subplots(figsize=(6.0, 2.7))
ax.barh([i.replace("_mean", " (μ)").replace("_std", " (σ)").replace("_", " ") for i in imp.index], imp.values, color="#257de0", height=0.6, zorder=3)
for y, v in enumerate(imp.values):
    ax.text(v + 0.003, y, f"{v:.3f}", va="center", fontsize=7, color=INK)
ax.set_xlabel("Mean decrease in impurity"); ax.grid(axis="y", visible=False); ax.tick_params(axis="y", labelsize=7.5)
ax.set_title("Top-12 fingerprint features (Random-Forest device-class identifier)", loc="left", fontsize=9)
plt.savefig("figures/f6_imp.png"); plt.close()

# F7 ROC + F8 F1 comparison
roc = json.load(open("fig_roc.json")); A = R["anomaly"]
names = list(roc)
short_n = {"Isolation Forest": "IF", "One-Class SVM": "OC-SVM", "LOF": "LOF", "Autoencoder": "AE",
           "Device DNA (Mahalanobis)": "DNA-Mahal.", "Ensemble (IF+AE+DNA)": "Ensemble"}
fig, axs = plt.subplots(1, 2, figsize=(7.4, 3.0), gridspec_kw=dict(width_ratios=[1, 1.15]))
ax = axs[0]
for i, n in enumerate(names):
    f, t = roc[n]
    ax.plot(f, t, lw=2 if "Ensemble" in n else 1.4, color=CAT[i], label=f"{short_n[n]} (AUC {A[n]['AUC']:.3f})")
ax.plot([0, 1], [0, 1], ls="--", color="#aaaaaa", lw=0.8)
ax.set_xscale("symlog", linthresh=0.01); ax.set_xlim(0, 1); ax.set_ylim(0, 1.01)
ax.set_xlabel("False-positive rate (symlog)"); ax.set_ylabel("True-positive rate")
ax.legend(fontsize=6.3, loc="lower right"); ax.set_title("(a) ROC curves - test days 8-10", loc="left", fontsize=9)
ax = axs[1]; x = np.arange(len(names)); w = 0.38
r1 = ax.bar(x - w / 2, [A[n]["F1"] for n in names], w - 0.03, color="#84b9f3", label="Raw window alerts", zorder=3)
r2 = ax.bar(x + w / 2, [A[n]["F1_s"] for n in names], w - 0.03, color="#1b64be", label="2-of-3 smoothed", zorder=3)
for rr in list(r2):
    ax.text(rr.get_x() + rr.get_width() / 2, rr.get_height() + 0.015, f"{rr.get_height():.2f}", ha="center", fontsize=6.5, color=INK)
ax.set_xticks(x); ax.set_xticklabels([short_n[n] for n in names], fontsize=7, rotation=20)
ax.set_ylim(0, 1.08); ax.set_ylabel("F1-score"); ax.grid(axis="x", visible=False)
ax.legend(fontsize=6.8, loc="upper left", ncol=2); ax.set_title("(b) F1-score by detector", loc="left", fontsize=9)
plt.tight_layout(); plt.savefig("figures/f7_roc.png"); plt.close()

# F9 per-attack recall heatmap
ep = pd.DataFrame(R["episodes"])
ep["case"] = ep.attack + " · " + ep.device
mods = ["Isolation Forest", "One-Class SVM", "LOF", "Autoencoder", "Device DNA (Mahalanobis)", "window_recall"]
H = ep[mods].values
fig, ax = plt.subplots(figsize=(6.6, 4.0))
ax.imshow(H, cmap=BLUE, vmin=0, vmax=1, aspect="auto"); ax.grid(False)
ax.set_xticks(range(len(mods))); ax.set_xticklabels([short_n.get(m, "Ensemble") for m in mods], fontsize=7.5)
ax.set_yticks(range(len(ep))); ax.set_yticklabels(ep.case, fontsize=7.2)
for i in range(H.shape[0]):
    for j in range(H.shape[1]):
        ax.text(j, i, f"{H[i,j]*100:.0f}%", ha="center", va="center", fontsize=6.8, color="white" if H[i, j] > .55 else INK)
ax.set_title("Window-level recall per injected episode (smoothed alerts)", loc="left", fontsize=9)
plt.savefig("figures/f9_attacks.png"); plt.close()

# F10 risk timelines
tf = pd.read_csv("test_frame.csv.gz")
cases = [("CAM-02", 7, "CAM-02 - Mirai scan (09:10) then DDoS flood (11:30)"),
         ("LK-02", 9, "LK-02 - data exfiltration (02:00-03:30)"),
         ("TH-01", 9, "TH-01 - device spoofing / identity clone (15:00-16:30)")]
fig, axs = plt.subplots(3, 1, figsize=(7.2, 5.0), sharex=True)
for ax, (dev, day, title) in zip(axs, cases):
    d = tf[(tf.device_id == dev) & (tf.t // 1440 == day)]
    h = (d.t % 1440) / 60
    for lo, hi, l in [(0, 30, "Low"), (30, 60, "Medium"), (60, 80, "High"), (80, 100, "Critical")]:
        ax.axhspan(lo, hi, color=STATUS[l], alpha=0.07, lw=0)
    att = d.label != "benign"
    ax.fill_between(h, 0, 100, where=att, color="#dddddd", step="mid", lw=0, label="injected episode")
    ax.plot(h, d.risk, color="#257de0", lw=1.2, label="risk score")
    ax.set_ylim(0, 100); ax.set_ylabel("Risk"); ax.set_title(title, loc="left", fontsize=8.5)
    ax.text(23.9, 15, "Low", ha="right", fontsize=6.5, color=INK2); ax.text(23.9, 70, "High", ha="right", fontsize=6.5, color=INK2)
    ax.text(23.9, 88, "Critical", ha="right", fontsize=6.5, color=INK2)
axs[0].legend(fontsize=7, loc="upper left", ncol=2)
axs[-1].set_xlabel("Hour of day"); axs[-1].set_xlim(0, 24); axs[-1].set_xticks(range(0, 25, 3))
plt.tight_layout(); plt.savefig("figures/f10_risk.png"); plt.close()

# F11 fleet risk heatmap (hourly max)
tf["hr"] = tf.t // 60 - 7 * 24
piv = tf.groupby(["device_id", "hr"]).risk.max().unstack()
order = [d for t in TYPES for d in tf[tf.device_type == t].device_id.unique()]
piv = piv.loc[order]
risk_cmap = LinearSegmentedColormap.from_list("r", [(0, "#f2f8f2"), (0.3, "#cfe9cf"), (0.45, "#fbe3a6"),
                                                    (0.65, "#f18a59"), (0.85, "#dc3c3d"), (1, "#8f1d1e")])
fig, ax = plt.subplots(figsize=(7.4, 3.9))
im = ax.imshow(piv.values, cmap=risk_cmap, vmin=0, vmax=100, aspect="auto", interpolation="nearest"); ax.grid(False)
ax.set_yticks(range(len(order))); ax.set_yticklabels(order, fontsize=6.6)
ax.set_xticks(range(0, 72, 6)); ax.set_xticklabels([f"D{8 + i // 24}\n{i % 24:02d}h" for i in range(0, 72, 6)], fontsize=6.5)
for k in (24, 48):
    ax.axvline(k - 0.5, color="#555", lw=0.6)
cb = plt.colorbar(im, ax=ax, fraction=0.025, pad=0.01); cb.set_label("hourly peak risk (0-100)", fontsize=7); cb.ax.tick_params(labelsize=6.5)
ax.set_title("Fleet risk heat-map, test days 8-10 (24 devices × 72 hours)", loc="left", fontsize=9)
plt.savefig("figures/f11_fleet.png"); plt.close()
print("figures written to", os.path.abspath("figures"))
