"""Risk scoring and alert logic (report sections 4.3 and 4.4)."""
import numpy as np
import pandas as pd

LEVELS = [(80, "Critical"), (60, "High"), (30, "Medium"), (-1, "Low")]
LEVEL_ORDER = {"Low": 0, "Medium": 1, "High": 2, "Critical": 3}
EWMA_ALPHA = 0.3


def exceedance(z, thr):
    """Smooth exceedance e = sigmoid((z - tau) / (0.25 tau))."""
    z, thr = np.asarray(z, float), np.asarray(thr, float)
    return 1 / (1 + np.exp(-(z - thr) / (0.25 * np.maximum(thr, 1))))


def ewma_step(prev, e, alpha=EWMA_ALPHA):
    """A_t = alpha * e_t + (1 - alpha) * A_{t-1}; first value starts at e."""
    return e if prev is None else alpha * e + (1 - alpha) * prev


def risk_score(A, M, C):
    """R = 100 * min(1, 0.7 * A * (0.6 + 0.4 C) + 0.3 M)."""
    return 100 * np.clip(0.7 * np.asarray(A) * (0.6 + 0.4 * np.asarray(C)) + 0.3 * np.asarray(M), 0, 1)


def level(r: float) -> str:
    for lo, name in LEVELS:
        if r >= lo:
            return name
    return "Low"


def levels(r) -> pd.Categorical:
    return pd.cut(np.asarray(r), [-1, 30, 60, 80, 101], labels=["Low", "Medium", "High", "Critical"], right=False)


def alert_rule(flags, k=2, n=3):
    """2-of-3 persistence rule over a boolean sequence."""
    return pd.Series(np.asarray(flags, int)).rolling(n, min_periods=1).sum().values >= k
