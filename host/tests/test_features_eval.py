import numpy as np
import pandas as pd
import pytest

from csiwall.evaluate import (
    Fold,
    alarm_onsets,
    assert_disjoint,
    cross_validate,
    detection_latencies,
    false_alarms_per_hour,
    leave_one_group_out,
)
from csiwall.features import FeatureConfig, extract_features, feature_columns, window_features
from csiwall.models import ThresholdDetector, make_gbm
from csiwall.recording import Labels, LinkData, Recording

FS = 100.0


def _link(duration_s: float, motion: bool, seed: int, breathing_hz: float | None = None):
    rng = np.random.default_rng(seed)
    n = int(duration_s * FS)
    t = np.arange(n) / FS + rng.normal(0, 0.0005, n)  # small timing jitter
    t = np.sort(t)
    k = 52
    shape = 10 + 3 * np.sin(np.linspace(0, 6, k))
    amp = np.tile(shape, (n, 1)) + rng.normal(0, 0.15, (n, k))
    if motion:
        # multipath change: a few Hz modulation with a subcarrier-dependent phase
        f = 2.0
        amp += 1.5 * np.sin(2 * np.pi * f * t[:, None] + np.linspace(0, 3, k)[None, :])
    if breathing_hz:
        amp += 0.4 * np.sin(2 * np.pi * breathing_hz * t[:, None] + np.linspace(0, 1, k)[None, :])
    return LinkData(t, amp.astype(np.float32), rssi=np.full(n, -60.0))


def _rec(rec_id, label, seed, day):
    return Recording(
        rec_id, {"l0": _link(60, label == 1, seed)}, Labels.constant(label), {"day": day}
    )


def test_variance_and_band_features_respond_to_motion():
    cfg = FeatureConfig()
    still = extract_features(_rec("a", 0, 1, "d1"), cfg)
    moving = extract_features(_rec("b", 1, 2, "d1"), cfg)
    assert moving["l0__var_mean"].median() > 5 * still["l0__var_mean"].median()
    # the injected 2 Hz motion lands in the 2-5 Hz band
    assert moving["l0__relpow_2-5Hz"].median() > 0.5


def test_breathing_band_with_long_window():
    rec = Recording("br", {"l0": _link(90, False, 3, breathing_hz=0.25)}, Labels.constant(1), {})
    df = extract_features(rec, FeatureConfig(window_s=30.0, hop_s=5.0))
    assert df["l0__relpow_0p1-0p5Hz"].median() > 0.5


def test_window_count_and_causal_label():
    rec = Recording(
        "r", {"l0": _link(30, False, 4)}, Labels(np.array([0.0, 15.0]), np.array([0, 1])), {}
    )
    df = extract_features(rec, FeatureConfig(window_s=4, hop_s=1))
    assert len(df) == 26  # floor((30 - 4) / 1) + 1, minus edge effects of jitter
    # a window is labelled by its end time
    assert (df.loc[df["t_end"] < 15, "label"] == 0).all()
    assert (df.loc[df["t_end"] >= 15, "label"] == 1).all()


def test_two_links_produce_cross_feature():
    rec = Recording("x", {"a": _link(20, True, 5), "b": _link(20, True, 6)}, Labels.constant(1), {})
    df = extract_features(rec, FeatureConfig())
    assert "x_a_b__pc1_absc" in df.columns
    assert "a__var_mean" in feature_columns(df) and "b__var_mean" in feature_columns(df)


def test_window_features_constant_input_is_finite():
    f = window_features(np.ones((400, 10), dtype=np.float32), FS)
    assert all(np.isfinite(v) for v in f.values())


def test_leave_one_group_out_never_shares_recordings():
    recs = [_rec(f"r{i}", i % 2, i, f"day{i // 2}") for i in range(6)]
    df = pd.concat([extract_features(r) for r in recs], ignore_index=True)
    folds = list(leave_one_group_out(df["day"]))
    assert len(folds) == 3
    for f in folds:
        assert_disjoint(f, df["rec_id"])
        assert not (f.train & f.test).any()


def test_assert_disjoint_catches_leak():
    df = pd.DataFrame({"rec_id": ["a", "a", "b"]})
    with pytest.raises(AssertionError):
        assert_disjoint(
            Fold("bad", np.array([1, 0, 1], bool), np.array([0, 1, 0], bool)), df["rec_id"]
        )


def test_models_separate_synthetic_presence():
    recs = [_rec(f"r{i}", i % 2, 10 + i, f"day{i // 2}") for i in range(8)]
    df = pd.concat([extract_features(r) for r in recs], ignore_index=True)
    y = df["label"].to_numpy()
    folds = list(leave_one_group_out(df["day"]))
    for make in (lambda: ThresholdDetector("l0__var_mean"), lambda: make_gbm(0)):
        oof = cross_validate(df, feature_columns(df), y, folds, make)
        assert (oof["y_pred"] == oof["y_true"]).mean() > 0.95


def test_alarm_onsets_and_false_alarms_per_hour():
    assert alarm_onsets(np.array([1, 1, 0, 1, 0, 0, 1])).tolist() == [0, 3, 6]
    # one hour of empty room (3600 windows at 1 s hop) with 3 separate alarm bursts
    pred = np.zeros(3600, int)
    pred[[100, 101, 2000, 3000]] = 1
    df = pd.DataFrame({"rec_id": "night", "t_end": np.arange(3600.0), "y_true": 0, "y_pred": pred})
    rate, n, hours = false_alarms_per_hour(df, hop_s=1.0)
    assert (n, hours, rate) == (3, 1.0, 3.0)


def test_detection_latency():
    t = np.arange(20.0)
    y = np.array([0] * 5 + [1] * 5 + [0] * 5 + [1] * 5)
    p = np.array(
        [0] * 7 + [1] * 3 + [0] * 10
    )  # detects the first onset after 2 s, misses the second
    lat, missed = detection_latencies(t, y, p, max_latency_s=4)
    assert lat.tolist() == [2.0] and missed == 1
