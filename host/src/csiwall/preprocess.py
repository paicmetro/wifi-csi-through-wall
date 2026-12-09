"""Signal conditioning applied before feature extraction."""

from __future__ import annotations

import numpy as np
from scipy.ndimage import median_filter

_MAD_TO_SIGMA = 1.4826


def hampel(
    x: np.ndarray, window: int = 7, n_sigmas: float = 3.0, floor_frac: float = 1.0
) -> np.ndarray:
    """Hampel filter along axis 0 (time), independently for every column.

    A sample is an outlier when it deviates from the rolling median by more than
    ``n_sigmas`` sigmas; outliers are replaced by the rolling median. Sigma is the rolling
    robust estimate (1.4826 x MAD), but never below ``floor_frac`` x the column's global
    standard deviation. The floor matters because CSI is int8-quantised: in a static scene
    the MAD (even the global one) is often exactly 0, and without a floor every single
    quantisation step would be "repaired", flattening the very fluctuations we measure.
    """
    if window < 3 or window % 2 == 0:
        raise ValueError("window must be an odd integer >= 3")
    x = np.asarray(x, dtype=np.float32)
    size = (window,) + (1,) * (x.ndim - 1)
    med = median_filter(x, size=size, mode="nearest")
    dev = np.abs(x - med)
    sigma = _MAD_TO_SIGMA * median_filter(dev, size=size, mode="nearest")
    sigma = np.maximum(sigma, floor_frac * x.std(axis=0) + 1e-9)
    out = x.copy()
    mask = dev > n_sigmas * sigma
    out[mask] = med[mask]
    return out


def normalize_per_packet(amp: np.ndarray, eps: float = 1e-6) -> np.ndarray:
    """Divide every packet by its mean amplitude across subcarriers.

    Removes the common gain of each packet (AGC steps, TX power, path loss), leaving the
    frequency-selective shape that motion changes. Used when the chip gives no gain fields
    or as a robust default.
    """
    m = amp.mean(axis=1, keepdims=True)
    return amp / np.maximum(m, eps)


def resample_uniform(
    t: np.ndarray, x: np.ndarray, fs: float, t0: float | None = None, t1: float | None = None
) -> tuple[np.ndarray, np.ndarray]:
    """Linear interpolation of irregular samples ``x`` (N, ...) onto a uniform ``fs`` grid."""
    t = np.asarray(t, dtype=np.float64)
    if np.any(np.diff(t) <= 0):
        order = np.argsort(t, kind="stable")
        t, x = t[order], x[order]
        keep = np.concatenate([[True], np.diff(t) > 0])
        t, x = t[keep], x[keep]
    t0 = t[0] if t0 is None else t0
    t1 = t[-1] if t1 is None else t1
    grid = t0 + np.arange(int(np.floor((t1 - t0) * fs)) + 1) / fs
    x2 = x.reshape(len(t), -1)
    out = np.empty((len(grid), x2.shape[1]), dtype=np.float32)
    for k in range(x2.shape[1]):
        out[:, k] = np.interp(grid, t, x2[:, k])
    return grid, out.reshape((len(grid),) + x.shape[1:])


def sanitize_phase(csi: np.ndarray, subcarrier_idx: np.ndarray) -> np.ndarray:
    """Remove the per-packet linear phase term (STO/SFO slope + CFO offset).

    Unwraps the phase across subcarriers and subtracts the least-squares line
    ``a * k + b`` for every packet. What remains is the part of the phase that differs
    between subcarriers in a non-linear way, which is what multipath changes.
    """
    k = np.asarray(subcarrier_idx, dtype=np.float64)
    ph = np.unwrap(np.angle(csi), axis=-1)
    A = np.stack([k, np.ones_like(k)], axis=1)  # (K, 2)
    coef, *_ = np.linalg.lstsq(A, ph.T, rcond=None)  # (2, N)
    return (ph - (A @ coef).T).astype(np.float32)
