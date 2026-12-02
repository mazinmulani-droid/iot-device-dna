"""Train all models offline, save the bundle for the live system, and check the numbers
against the values published in the project report.

    python -m scripts.train
"""
import json
import sys

from dna import config
from dna.training import ENSEMBLE, run

# Headline numbers quoted in the report (Abstract, Tables 7-9, Section 6.4)
REPORT = {
    "fp_type_acc": 0.9885, "fp_dev_acc": 0.7888,
    "ensemble_auc": 0.966, "ensemble_f1_s": 0.937, "ensemble_p_s": 0.972, "ensemble_r_s": 0.904,
    "episodes_detected": 12, "false_alarms_per_device_day": 0.389,
    "benign_risk_p99": 24.82, "attack_risk_median": 61.26,
}


def summary(r):
    e = r["anomaly"][ENSEMBLE]
    return {
        "fp_type_acc": round(r["fp_type_acc"], 4), "fp_dev_acc": round(r["fp_dev_acc"], 4),
        "ensemble_auc": round(e["AUC"], 3), "ensemble_f1_s": round(e["F1_s"], 3),
        "ensemble_p_s": round(e["Precision_s"], 3), "ensemble_r_s": round(e["Recall_s"], 3),
        "episodes_detected": sum(ep["detected"] for ep in r["episodes"]),
        "false_alarms_per_device_day": r["false_alarms_per_device_day"],
        "benign_risk_p99": r["benign_risk_p99"], "attack_risk_median": r["attack_risk_median"],
    }


def main():
    results, bundle, frames = run()
    out = config.REPORT_DIR
    out.mkdir(exist_ok=True)
    json.dump(results, open(out / "results.json", "w"), indent=1, default=str)
    json.dump(frames["roc"], open(out / "fig_roc.json", "w"))
    frames["pca"].to_csv(out / "fig_pca.csv", index=False)
    frames["profile"].to_csv(out / "fig_profile.csv")
    frames["test"].to_csv(out / "test_frame.csv.gz", index=False, compression="gzip")
    path = bundle.save()

    got = summary(results)
    print(f"\nSaved model bundle -> {path}")
    print(f"Saved results      -> {out / 'results.json'}\n")
    print(f"{'metric':<30}{'report':>10}{'this run':>12}   match")
    ok = True
    for k, v in REPORT.items():
        g = got[k]
        tol = 0.0 if isinstance(v, int) else max(0.006, abs(v) * 0.01)
        good = abs(g - v) <= tol
        ok &= good
        print(f"{k:<30}{v:>10}{g:>12}   {'yes' if good else 'NO'}")
    print(f"\nTotal runtime: {results['total_runtime_s']} s")
    if not ok:
        print("WARNING: some metrics differ from the report by more than rounding.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
