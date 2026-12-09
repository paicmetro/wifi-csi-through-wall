"""Sliding-window features from CSI amplitude.

Pipeline per link: Hampel filter -> per-packet normalisation -> uniform resampling ->
windows of ``window_s`` every ``hop_s`` -> features. With two or more links, cross-link
features (correlation of the dominant motion component) are added.

Every window is labelled with the label at its *end* time, i.e. what a causal real-time
detector could know at that moment.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.signal import welch

from .preprocess import hampel, normalize_per_packet, resample_uniform
from .recording import LinkData, Recording

DEFAULT_BANDS: tuple[tuple[float, float], ...] = (
    (0.1, 0.5),  # breathing
    (0.5, 2.0),  # slow body motion
    (2.0, 5.0),
    (5.0, 10.0),
    (10.0, 25.0),  # fast limb motion
)


@dataclass(frozen=True)
class FeatureConfig:
    fs: float = 100.0
    window_s: float = 4.0
    hop_s: float = 1.0
    bands: tuple[tuple[float, float], ...] = DEFAULT_BANDS
    hampel_window: int = 7
    hampel_sigmas: float = 3.0
    min_packet_frac: float = 0.5  # windows with fewer real packets are dropped


def _band_name(lo: float, hi: float) -> str:
    return f"{lo:g}-{hi:g}Hz".replace(".", "p")


def prepare_link(link: LinkData, cfg: FeatureConfig) -> tuple[np.ndarray, np.ndarray]:
    """Return (uniform time grid, conditioned amplitude on that grid)."""
    amp = hampel(link.amp, cfg.hampel_window, cfg.hampel_sigmas)
    amp = normalize_per_packet(amp)
    return resample_uniform(link.t, amp, cfg.fs)


def _pc1(x: np.ndarray) -> tuple[np.ndarray, float, float]:
    """First principal component time series of a (W, K) window, its std and variance share."""
    xc = x - x.mean(axis=0, keepdims=True)
    u, s, _ = np.linalg.svd(xc, full_matrices=False)
    total = float(np.sum(s**2)) + 1e-12
    pc = u[:, 0] * s[0]
    return pc, float(np.std(pc)), float(s[0] ** 2 / total)


def window_features(x: np.ndarray, fs: float, bands=DEFAULT_BANDS) -> dict[str, float]:
    """Features of one conditioned amplitude window ``x`` of shape (W, K)."""
    return _window_features_pc(x, fs, bands)[0]


def _window_features_pc(x: np.ndarray, fs: float, bands) -> tuple[dict[str, float], np.ndarray]:
    var_t = x.var(axis=0)
    mean_t = x.mean(axis=0)
    pc, pc_std, pc_share = _pc1(x)
    f = {
        "var_mean": float(var_t.mean()),
        "var_median": float(np.median(var_t)),
        "var_p90": float(np.percentile(var_t, 90)),
        "cv_mean": float((np.sqrt(var_t) / np.maximum(np.abs(mean_t), 1e-6)).mean()),
        "diff_mean": float(np.abs(np.diff(x, axis=0)).mean()),
        "pc1_std": pc_std,
        "pc1_share": pc_share,
    }
    # mean pairwise correlation between subcarrier time series (motion moves them together)
    xs = x - mean_t
    norms = np.sqrt((xs**2).sum(axis=0)) + 1e-12
    c = (xs.T @ xs) / np.outer(norms, norms)
    k = c.shape[0]
    f["subcorr_mean"] = float((c.sum() - k) / (k * (k - 1))) if k > 1 else 0.0

    # Doppler-like spectrum of the dominant component; nperseg = whole window -> 1/window_s Hz
    freqs, psd = welch(pc, fs=fs, nperseg=len(pc), detrend="constant", window="hann")
    df_ = freqs[1] - freqs[0] if len(freqs) > 1 else fs
    total = float(psd[freqs > 0].sum() * df_) + 1e-12
    for lo, hi in bands:
        m = (freqs >= lo) & (freqs < hi)
        p = float(psd[m].sum() * df_) if np.any(m) else 0.0
        name = _band_name(lo, hi)
        f[f"logpow_{name}"] = float(np.log10(p + 1e-12))
        f[f"relpow_{name}"] = p / total
    f["spec_centroid"] = float((freqs * psd).sum() / (psd.sum() + 1e-12))
    return f, pc


def _window_starts(n: int, w: int, h: int) -> np.ndarray:
    if n < w:
        return np.empty(0, dtype=int)
    return np.arange(0, n - w + 1, h)


def extract_features(rec: Recording, cfg: FeatureConfig = FeatureConfig()) -> pd.DataFrame:
    """Windowed features for all links of a recording, one row per window."""
    grids = {name: prepare_link(link, cfg) for name, link in rec.links.items()}
    # common time span of all links
    t0 = max(g[0][0] for g in grids.values())
    t1 = min(g[0][-1] for g in grids.values())
    w = int(round(cfg.window_s * cfg.fs))
    h = int(round(cfg.hop_s * cfg.fs))
    n = int(np.floor((t1 - t0) * cfg.fs)) + 1
    starts = _window_starts(n, w, h)
    if len(starts) == 0:
        return pd.DataFrame()

    rows: list[dict] = []
    pcs: dict[str, list[np.ndarray]] = {name: [] for name in rec.links}
    for s in starts:
        ws, we = t0 + s / cfg.fs, t0 + (s + w - 1) / cfg.fs
        row: dict = {"rec_id": rec.rec_id, "t_start": ws, "t_end": we}
        ok = True
        for name, (tg, xg) in grids.items():
            i0 = int(round((ws - tg[0]) * cfg.fs))
            xw = xg[i0 : i0 + w]
            link = rec.links[name]
            a = int(np.searchsorted(link.t, ws, "left"))
            b = int(np.searchsorted(link.t, we, "right"))
            frac = (b - a) / w
            if frac < cfg.min_packet_frac or len(xw) < w:
                ok = False
                break
            feats, pc = _window_features_pc(xw, cfg.fs, cfg.bands)
            pcs[name].append(pc)
            row.update({f"{name}__{k}": v for k, v in feats.items()})
            row[f"{name}__pkt_frac"] = frac
            if link.rssi is not None:
                r = link.rssi[a:b]
                row[f"{name}__rssi_mean"] = float(r.mean()) if len(r) else np.nan
                row[f"{name}__rssi_std"] = float(r.std()) if len(r) else np.nan
        if not ok:
            for name in rec.links:
                if len(pcs[name]) > len(rows):
                    pcs[name].pop()
            continue
        names = list(rec.links)
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                a, b = pcs[names[i]][-1], pcs[names[j]][-1]
                r = np.corrcoef(a, b)[0, 1] if a.std() > 0 and b.std() > 0 else 0.0
                row[f"x_{names[i]}_{names[j]}__pc1_absc"] = float(abs(r))
        rows.append(row)

    df = pd.DataFrame(rows)
    df["label"] = rec.labels.at(df["t_end"].to_numpy())
    for k, v in rec.meta.items():
        df[k] = v
    return df


def feature_columns(df: pd.DataFrame) -> list[str]:
    """Model input columns: everything produced per link (``link__feat``) or cross-link."""
    return [c for c in df.columns if "__" in c and not c.endswith("__pkt_frac")]
