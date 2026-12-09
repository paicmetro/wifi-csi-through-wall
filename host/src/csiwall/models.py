"""Detectors: a one-feature threshold baseline and gradient boosting on all features.

Gradient boosting = an ensemble of small decision trees, each fitted to the errors of the
previous ones; it works well on tabular features without scaling.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import f1_score


class ThresholdDetector:
    """Binary detector: presence if ``feature >= threshold``.

    The threshold is the value that maximises F1 on the training windows, so the
    baseline is tuned only on training data, like the learned models.
    """

    def __init__(self, feature: str):
        self.feature = feature
        self.threshold_: float | None = None

    def fit(self, X: pd.DataFrame, y: np.ndarray) -> ThresholdDetector:
        s = X[self.feature].to_numpy()
        y = np.asarray(y).astype(int)
        cands = np.unique(np.quantile(s, np.linspace(0.0, 1.0, 201)))
        best, best_thr = -1.0, float(cands[0])
        for thr in cands:
            f = f1_score(y, (s >= thr).astype(int), zero_division=0)
            if f > best:
                best, best_thr = f, float(thr)
        self.threshold_ = best_thr
        return self

    def decision_function(self, X: pd.DataFrame) -> np.ndarray:
        return X[self.feature].to_numpy(dtype=float)

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        if self.threshold_ is None:
            raise RuntimeError("fit() first")
        return (self.decision_function(X) >= self.threshold_).astype(int)


def make_gbm(seed: int = 0) -> HistGradientBoostingClassifier:
    return HistGradientBoostingClassifier(
        max_iter=300,
        learning_rate=0.05,
        max_leaf_nodes=15,
        min_samples_leaf=20,
        l2_regularization=1.0,
        class_weight="balanced",
        random_state=seed,
    )
