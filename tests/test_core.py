"""Unit tests: features, risk maths, alert rule, and live-vs-offline scoring equivalence."""
import numpy as np
import pandas as pd
import pytest

from dna import config
from dna.detectors import Bundle
from dna.features import DNA_FEATURES, MODEL_FEATURES, NET_FEATURES, dna_vector, transform
from dna.risk import alert_rule, exceedance, level, risk_score
from dna.simulation import sim
from services.scorer import diagnose

HAVE_MODELS = (config.MODELS_DIR / "dna_bundle.joblib").exists()
needs_models = pytest.mark.skipif(not HAVE_MODELS, reason="run `python -m scripts.train` first")


@pytest.fixture(scope="module")
def fleet():
    df, devices, episodes = sim.build()
    return df, devices, episodes


@pytest.fixture(scope="module")
def bundle():
    return Bundle.load()


# ------------------------------------------------------------------ risk maths
def test_risk_levels_follow_report_bands():
    assert level(0) == "Low" and level(29.9) == "Low"
    assert level(30) == "Medium" and level(59.9) == "Medium"
    assert level(60) == "High" and level(79.9) == "High"
    assert level(80) == "Critical" and level(100) == "Critical"


def test_risk_score_formula():
    # R = 100 * min(1, 0.7*A*(0.6+0.4C) + 0.3M)
    assert risk_score(0, 0, 1) == 0
    assert risk_score(1, 0, 1) == pytest.approx(70)
    assert risk_score(1, 0, 0) == pytest.approx(42)
    assert risk_score(0, 1, 0.3) == pytest.approx(30)
    assert risk_score(1, 1, 1) == 100          # clipped


def test_exceedance_is_half_at_threshold():
    assert exceedance(5.0, 5.0) == pytest.approx(0.5)
    assert exceedance(10.0, 5.0) > 0.95
    assert exceedance(0.0, 5.0) < 0.05


def test_two_of_three_alert_rule():
    flags = [0, 1, 0, 0, 1, 1, 0, 1, 0, 0]
    assert alert_rule(flags).tolist() == [False, False, False, False, False, True, True, True, False, False]


# ------------------------------------------------------------------ features
def test_transform_produces_17_features(fleet):
    df = fleet[0].head(500)
    X = transform(df)
    assert list(X.columns) == MODEL_FEATURES and len(MODEL_FEATURES) == 17
    assert np.isfinite(X.values).all()


def test_dna_vector_layout(fleet):
    df = fleet[0]
    X = transform(df[df.device_id == "TH-01"].head(15))
    v = dna_vector(X)
    assert v.shape == (24,) and len(DNA_FEATURES) == 24
    assert DNA_FEATURES[0] == f"{NET_FEATURES[0]}_mean" and DNA_FEATURES[1] == f"{NET_FEATURES[0]}_std"


# ------------------------------------------------------------------ models
@needs_models
def test_bundle_feature_order_matches(bundle):
    assert list(bundle.rf_type.feature_names_in_) == DNA_FEATURES
    assert set(bundle.devices) == {f"{sim.PREFIX[t]}-{i:02d}" for t in sim.TYPES for i in range(1, 5)}


@needs_models
def test_live_scoring_equals_offline_scores(fleet, bundle):
    """The live scorer must give exactly the ensemble score the offline evaluation reported."""
    path = config.REPORT_DIR / "test_frame.csv.gz"
    if not path.exists():
        pytest.skip("no offline test frame")
    ref = pd.read_csv(path, usecols=["device_id", "t", "ens_score"])
    df = fleet[0]
    for dev in ["CAM-02", "TH-01", "LK-02", "MS-03"]:
        part = df[(df.device_id == dev) & (df.day >= 7)].iloc[::37]
        tname = part.device_type.iloc[0]
        _, z, _ = bundle.score_windows(tname, part.device_id.values, transform(part).values)
        exp = ref[ref.device_id == dev].set_index("t").loc[part.t, "ens_score"].values
        np.testing.assert_allclose(z, exp, rtol=1e-6, atol=1e-6)


@needs_models
def test_spoofed_device_fails_identity_check(fleet, bundle):
    df = fleet[0]
    X = transform(df)
    spoof = X[(df.device_id == "TH-01") & (df.label == "Device spoofing")].iloc[:15]
    benign = X[(df.device_id == "TH-01") & (df.day == 6)].iloc[:15]
    p_sp, pred_sp, _ = bundle.identity(pd.DataFrame([dna_vector(spoof)], columns=DNA_FEATURES), ["TempHumidity"])
    p_ok, pred_ok, _ = bundle.identity(pd.DataFrame([dna_vector(benign)], columns=DNA_FEATURES), ["TempHumidity"])
    assert pred_sp[0] == "SmartPlug" and p_sp[0] < 0.2
    assert pred_ok[0] == "TempHumidity" and p_ok[0] > 0.8


# ------------------------------------------------------------------ incident diagnosis
def test_diagnosis_rules():
    def cause(top, m=0.0, pred="X", claimed="X"):
        return diagnose([{"feature": f, "z": v} for f, v in top], m, pred, claimed)[0]
    assert cause([("uniq_dst_ip", 150), ("failed_conn", 110), ("syn_count", 18)]).startswith("Network scanning")
    assert cause([("syn_count", 60), ("bytes_out", 12), ("uniq_dst_ip", 9)]).startswith("SYN / DDoS")
    assert cause([("topic_count", 27), ("out_in_ratio", 14), ("iat_std", -8)]).startswith("MQTT")
    assert "exfiltration" in cause([("out_in_ratio", 32), ("bytes_out", 20), ("uniq_dst_ip", 9.8)], 1.0, "IPCamera", "SmartLock")
    assert cause([("failed_conn", 40), ("syn_count", 25), ("msg_rate", -4), ("iat_mean", 3)]).startswith("Connectivity")
    assert cause([("payload_mean", 25), ("iat_std", 14), ("iat_mean", 6), ("uniq_dst_ip", 9), ("msg_rate", -11)], 1.0, "SmartPlug",
                 "TempHumidity").startswith("Identity mismatch")
    assert cause([("sensor_mean", 9), ("sensor_std", -3)]).startswith("Implausible")
    assert cause([("payload_std", -8.7), ("sensor_std", -4.2), ("iat_mean", 1.8)]).startswith("Stuck")


def test_live_fleet_matches_sim_build():
    from services.device_sim import ALL_FIELDS, LOOP_START, Fleet
    df, devs, _ = sim.build(inject_episodes=False)
    df = df[df.t >= LOOP_START]
    fleet_live = Fleet()
    assert fleet_live.devices == devs
    for dev, grp in df.groupby("device_id", sort=False):
        for f in ALL_FIELDS:
            np.testing.assert_array_equal(fleet_live.data[dev][f], grp[f].to_numpy())
