"""Anomaly detectors (report section 4.2) and the saved model bundle used by the live scorer."""
from dataclasses import dataclass, field

import joblib
import numpy as np
import pandas as pd

from . import config
from .features import MODEL_FEATURES, DNA_FEATURES

ENSEMBLE_MEMBERS = ["Isolation Forest", "Autoencoder", "Device DNA (Mahalanobis)"]
BUNDLE_FILE = "dna_bundle.joblib"
RF_DEVICE_FILE = "rf_device.joblib"   # offline-only device identifier (large)


def fit_dna(X_benign: np.ndarray):
    """Per-device baseline: mean vector and inverse (regularised) covariance."""
    mu = X_benign.mean(axis=0)
    cov = np.cov(X_benign, rowvar=False) + 1e-2 * np.eye(X_benign.shape[1])
    return mu, np.linalg.inv(cov)


def dna_distance(X: np.ndarray, mu: np.ndarray, icov: np.ndarray) -> np.ndarray:
    """Mahalanobis distance of each window to the device's own baseline."""
    d = X - mu
    return np.sqrt(np.einsum("ij,jk,ik->i", d, icov, d))


def ae_score(model, X: np.ndarray) -> np.ndarray:
    return ((model.predict(X) - X) ** 2).mean(axis=1)


@dataclass
class TypeModel:
    """Everything needed to score one device class."""
    scaler: object
    iforest: object
    autoencoder: object
    norm: dict            # detector -> (median, iqr) on the benign validation day
    thresholds: dict      # detector -> 99.5th percentile threshold (raw score scale)
    ens_threshold: float  # 99.5th percentile of the ensemble z-score
    criticality: float


@dataclass
class DeviceBaseline:
    device_id: str
    device_type: str
    mu: np.ndarray
    icov: np.ndarray
    version: int = 1


@dataclass
class Bundle:
    types: dict                       # type -> TypeModel
    devices: dict                     # device_id -> DeviceBaseline
    rf_type: object                   # Random-Forest class identifier on DNA vectors
    rf_device: object                 # Random-Forest device identifier on DNA vectors
    class_profile: dict               # type -> median raw profile (for radar charts)
    meta: dict = field(default_factory=dict)

    # ------------------------------------------------------------------ scoring
    def score_windows(self, device_type: str, device_ids, X17: np.ndarray):
        """Score transformed windows of one class. Returns dict of raw scores + ensemble z."""
        tm = self.types[device_type]
        Xs = tm.scaler.transform(pd.DataFrame(np.asarray(X17), columns=MODEL_FEATURES))
        s_if = -tm.iforest.score_samples(Xs)
        s_ae = ae_score(tm.autoencoder, Xs)
        s_dna = np.zeros(len(Xs))
        for dev in set(device_ids):
            m = np.asarray(device_ids) == dev
            b = self.devices[dev]
            s_dna[m] = dna_distance(Xs[m], b.mu, b.icov)
        raw = {"Isolation Forest": s_if, "Autoencoder": s_ae, "Device DNA (Mahalanobis)": s_dna}
        z = sum((raw[k] - tm.norm[k][0]) / tm.norm[k][1] for k in ENSEMBLE_MEMBERS) / len(ENSEMBLE_MEMBERS)
        return raw, z, Xs

    def identity(self, dna_vectors: np.ndarray, claimed_types):
        """p_claimed, predicted class, mismatch M = 1 - p_claimed for each DNA vector."""
        proba = self.rf_type.predict_proba(dna_vectors)
        cls = list(self.rf_type.classes_)
        p = np.array([proba[i, cls.index(t)] for i, t in enumerate(claimed_types)])
        pred = [cls[j] for j in proba.argmax(1)]
        return p, pred, 1 - p

    def top_features(self, device_id: str, xs_row: np.ndarray, k: int = 3):
        """Features with the largest standardised deviation from the device baseline."""
        b = self.devices[device_id]
        sd = np.sqrt(np.clip(np.diag(np.linalg.inv(b.icov)), 1e-9, None))
        dev = (xs_row - b.mu) / sd
        order = np.argsort(-np.abs(dev))[:k]
        return [{"feature": MODEL_FEATURES[i], "z": round(float(dev[i]), 2)} for i in order]

    # ------------------------------------------------------------------ io
    def save(self, path=None):
        """Save the live bundle. The device-level identifier (~300 MB, used only in the offline
        evaluation) goes to its own file so the live services stay small enough for a 512 MB host."""
        path = path or config.MODELS_DIR / BUNDLE_FILE
        rf_device, self.rf_device = self.rf_device, None
        try:
            joblib.dump(self, path, compress=3)
        finally:
            self.rf_device = rf_device
        if rf_device is not None:
            joblib.dump(rf_device, config.MODELS_DIR / RF_DEVICE_FILE, compress=3)
        return path

    @staticmethod
    def load(path=None, with_device_model=False) -> "Bundle":
        b = joblib.load(path or config.MODELS_DIR / BUNDLE_FILE)
        if hasattr(b.rf_type, "n_jobs"):
            b.rf_type.n_jobs = 1
        for tm in b.types.values():
            if hasattr(tm.iforest, "n_jobs"):
                tm.iforest.n_jobs = 1
        if with_device_model and (config.MODELS_DIR / RF_DEVICE_FILE).exists():
            b.rf_device = joblib.load(config.MODELS_DIR / RF_DEVICE_FILE)
            if hasattr(b.rf_device, "n_jobs"):
                b.rf_device.n_jobs = 1
        return b


__all__ = ["Bundle", "TypeModel", "DeviceBaseline", "fit_dna", "dna_distance", "ae_score",
           "ENSEMBLE_MEMBERS", "MODEL_FEATURES", "DNA_FEATURES"]
