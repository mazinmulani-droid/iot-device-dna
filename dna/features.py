"""Behavioural feature set (report Table 3) and the transforms applied before modelling."""
import numpy as np
import pandas as pd

# 15 raw per-window features (report Table 3, rows 1-15)
RAW_FEATURES = ["msg_rate", "payload_mean", "payload_std", "iat_mean", "iat_std", "bytes_out", "bytes_in",
                "out_in_ratio", "uniq_dst_ip", "uniq_dst_port", "syn_count", "failed_conn", "topic_count",
                "sensor_mean", "sensor_std"]
# count / volume features that are log(1+x) transformed
LOG_FEATURES = ["msg_rate", "payload_std", "iat_std", "bytes_out", "bytes_in", "uniq_dst_ip", "uniq_dst_port",
                "syn_count", "failed_conn", "topic_count", "sensor_std"]
# 17 model features = 15 transformed + cyclic hour encoding
MODEL_FEATURES = RAW_FEATURES + ["hour_sin", "hour_cos"]
# 12 communication features used for the Device DNA fingerprint (sensor values excluded)
NET_FEATURES = ["msg_rate", "payload_mean", "payload_std", "iat_mean", "iat_std", "bytes_out", "bytes_in",
                "out_in_ratio", "uniq_dst_ip", "uniq_dst_port", "syn_count", "topic_count"]
DNA_FEATURES = [f"{f}_{s}" for f in NET_FEATURES for s in ("mean", "std")]
DNA_BLOCK = 15  # minutes per fingerprint block

FEATURE_INFO = {
    "msg_rate": ("MQTT messages per minute", "Flooding, outage"),
    "payload_mean": ("Mean payload size (B)", "Spoofing, firmware change"),
    "payload_std": ("Payload size std. dev. (B)", "Spoofing, firmware change"),
    "iat_mean": ("Mean inter-arrival time (s)", "Spoofing, link faults"),
    "iat_std": ("Timing jitter (s)", "Spoofing, link faults"),
    "bytes_out": ("Upstream bytes", "DDoS, exfiltration"),
    "bytes_in": ("Downstream bytes", "DDoS, exfiltration"),
    "out_in_ratio": ("log(out/in) bytes", "Exfiltration"),
    "uniq_dst_ip": ("Distinct destination IPs", "Scanning, C2 contact"),
    "uniq_dst_port": ("Distinct destination ports", "Scanning, C2 contact"),
    "syn_count": ("TCP SYNs sent", "Mirai scan, SYN flood"),
    "failed_conn": ("Failed connections", "Mirai scan, SYN flood"),
    "topic_count": ("Distinct MQTT topics", "Topic abuse"),
    "sensor_mean": ("Mean reported value", "False data, stuck sensor"),
    "sensor_std": ("Reported value variability", "False data, stuck sensor"),
    "hour_sin": ("sin(hour)", "Time-of-day context"),
    "hour_cos": ("cos(hour)", "Time-of-day context"),
}


def add_ratio(df: pd.DataFrame) -> pd.DataFrame:
    """Add out_in_ratio (log ratio of outbound to inbound bytes) if missing."""
    if "out_in_ratio" not in df:
        df = df.assign(out_in_ratio=np.log((df.bytes_out + 1) / (df.bytes_in + 1)))
    return df


def transform(df: pd.DataFrame) -> pd.DataFrame:
    """Raw windows (needs RAW_FEATURES + `hour`) -> 17 model features."""
    df = add_ratio(df)
    X = df[RAW_FEATURES].astype(float).copy()
    for c in LOG_FEATURES:
        X[c] = np.log1p(X[c].clip(lower=0))
    X["hour_sin"] = np.sin(2 * np.pi * df["hour"].astype(float) / 24)
    X["hour_cos"] = np.cos(2 * np.pi * df["hour"].astype(float) / 24)
    return X[MODEL_FEATURES]


def dna_vector(X_net_window: pd.DataFrame) -> np.ndarray:
    """Mean and std (ddof=1) of the 12 transformed NET features over one 15-window block."""
    m = X_net_window[NET_FEATURES].mean()
    s = X_net_window[NET_FEATURES].std()
    return np.array([v for f in NET_FEATURES for v in (m[f], s[f])], dtype=float)
