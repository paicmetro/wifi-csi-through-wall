"""Splits and metrics.

Rule of the project: test data never comes from a recording (or day) that contributed
training data. Neighbouring windows overlap and are nearly identical, so a random split
by window measures memorisation, not detection. ``random_window_split`` exists only to
show that inflation next to the honest numbers.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass

import numpy as np
import pandas as pd
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)

# --------------------------------------------------------------------------- splits


@dataclass(frozen=True)
class Fold:
    name: str
    train: np.ndarray  # boolean masks over the rows of the feature table
    test: np.ndarray


def leave_one_group_out(groups: pd.Series) -> Iterator[Fold]:
    """One fold per distinct group value (e.g. day, or setup for a public dataset)."""
    g = groups.to_numpy()
    for value in pd.unique(g):
        test = g == value
        yield Fold(str(value), ~test, test)


def random_window_split(n: int, test_frac: float = 0.2, seed: int = 0) -> Fold:
    """LEAKY on purpose: shuffles windows of the same recording into train and test."""
    rng = np.random.default_rng(seed)
    test = np.zeros(n, dtype=bool)
    test[rng.choice(n, size=int(round(test_frac * n)), replace=False)] = True
    return Fold("random-window (leaky)", ~test, test)


def assert_disjoint(fold: Fold, rec_ids: pd.Series) -> None:
    """Raise if any recording appears on both sides of the split."""
    r = rec_ids.to_numpy()
    shared = set(r[fold.train]) & set(r[fold.test])
    if shared:
        raise AssertionError(f"recordings in both train and test: {sorted(shared)[:5]}")


# --------------------------------------------------------------------------- metrics


def binary_metrics(y_true, y_pred, score=None) -> dict[str, float]:
    y_true = np.asarray(y_true).astype(int)
    y_pred = np.asarray(y_pred).astype(int)
    out = {
        "f1": f1_score(y_true, y_pred, zero_division=0),
        "precision": precision_score(y_true, y_pred, zero_division=0),
        "recall": recall_score(y_true, y_pred, zero_division=0),
        "accuracy": accuracy_score(y_true, y_pred),
        "n": len(y_true),
        "pos_frac": float(y_true.mean()) if len(y_true) else np.nan,
    }
    if score is not None and len(np.unique(y_true)) == 2:
        out["auc"] = roc_auc_score(y_true, score)
    else:
        out["auc"] = np.nan
    return out


def multiclass_metrics(y_true, y_pred, labels=None) -> dict:
    return {
        "macro_f1": f1_score(y_true, y_pred, average="macro", labels=labels, zero_division=0),
        "accuracy": accuracy_score(y_true, y_pred),
        "n": len(y_true),
        "confusion": confusion_matrix(y_true, y_pred, labels=labels),
    }


def alarm_onsets(y_pred: np.ndarray) -> np.ndarray:
    """Indices where the prediction switches 0 -> 1 (a sequence starting at 1 counts too)."""
    p = np.asarray(y_pred).astype(int)
    prev = np.concatenate([[0], p[:-1]])
    return np.flatnonzero((p == 1) & (prev == 0))


def false_alarms_per_hour(
    df: pd.DataFrame, pred_col: str = "y_pred", true_col: str = "y_true", hop_s: float = 1.0
) -> tuple[float, int, float]:
    """False alarms per hour of empty room.

    Within each recording, consecutive windows whose ground truth is "empty" (0) form
    empty segments; every 0->1 switch of the prediction inside such a segment is one false
    alarm. Returns (alarms per hour, number of alarms, empty hours).
    """
    n_alarms, empty_s = 0, 0.0
    for _, g in df.sort_values("t_end").groupby("rec_id", sort=False):
        y = g[true_col].to_numpy()
        p = g[pred_col].to_numpy()
        # split into runs of empty ground truth
        empty = y == 0
        if not empty.any():
            continue
        edges = np.flatnonzero(np.diff(np.concatenate([[0], empty.astype(int), [0]])))
        for a, b in zip(edges[0::2], edges[1::2], strict=True):
            n_alarms += len(alarm_onsets(p[a:b]))
            empty_s += (b - a) * hop_s
    hours = empty_s / 3600.0
    return (n_alarms / hours if hours > 0 else np.nan), n_alarms, hours


def detection_latencies(
    t: np.ndarray, y_true: np.ndarray, y_pred: np.ndarray, max_latency_s: float = 30.0
) -> tuple[np.ndarray, int]:
    """Delay from every true 0->1 onset to the first positive prediction at or after it.

    Returns (latencies in seconds for detected onsets, number of missed onsets).
    """
    t = np.asarray(t, dtype=float)
    onsets = alarm_onsets((np.asarray(y_true) > 0).astype(int))
    lat, missed = [], 0
    p = np.asarray(y_pred).astype(int)
    for i in onsets:
        hits = np.flatnonzero(p[i:] == 1)
        if len(hits) and t[i + hits[0]] - t[i] <= max_latency_s:
            lat.append(t[i + hits[0]] - t[i])
        else:
            missed += 1
    return np.asarray(lat), missed


def summarize_binary(oof: pd.DataFrame, hop_s: float) -> dict[str, float]:
    """Pooled out-of-fold metrics for a presence detector + false alarms per empty hour."""
    m = binary_metrics(oof["y_true"], oof["y_pred"], oof["score"])
    fa_rate, fa_n, empty_h = false_alarms_per_hour(oof, hop_s=hop_s)
    per_fold = oof.groupby("fold").apply(
        lambda g: f1_score(g["y_true"], g["y_pred"], zero_division=0), include_groups=False
    )
    m.update(
        {
            "fa_per_hour": fa_rate,
            "fa_count": fa_n,
            "empty_hours": empty_h,
            "f1_fold_mean": float(per_fold.mean()),
            "f1_fold_min": float(per_fold.min()),
        }
    )
    return m


# --------------------------------------------------------------------------- CV driver


def cross_validate(
    df: pd.DataFrame,
    feature_cols: list[str],
    target: np.ndarray,
    folds: list[Fold],
    make_model: Callable[[], object],
    check_disjoint: bool = True,
) -> pd.DataFrame:
    """Fit on each fold's train rows, predict its test rows; returns out-of-fold predictions."""
    parts = []
    for fold in folds:
        if check_disjoint:
            assert_disjoint(fold, df["rec_id"])
        model = make_model()
        X_tr, X_te = df.loc[fold.train, feature_cols], df.loc[fold.test, feature_cols]
        y_tr = target[fold.train]
        model.fit(X_tr, y_tr)
        pred = model.predict(X_te)
        if hasattr(model, "predict_proba"):
            proba = model.predict_proba(X_te)
            score = proba[:, 1] if proba.shape[1] == 2 else np.full(len(pred), np.nan)
        else:
            score = model.decision_function(X_te)
        parts.append(
            pd.DataFrame(
                {
                    "fold": fold.name,
                    "rec_id": df.loc[fold.test, "rec_id"].to_numpy(),
                    "t_end": df.loc[fold.test, "t_end"].to_numpy(),
                    "y_true": target[fold.test],
                    "y_pred": pred,
                    "score": score,
                }
            )
        )
    return pd.concat(parts, ignore_index=True)
