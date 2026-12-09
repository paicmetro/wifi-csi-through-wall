"""CSI buffer conversion helpers.

Espressif stores each subcarrier as two signed bytes: imaginary part first, then real part.
Which buffer positions hold which subcarriers depends on chip, PHY format and CSI config,
so positions are either given explicitly (e.g. for a public dataset) or detected from data
(guard and DC positions are always ~0).
"""

from __future__ import annotations

import numpy as np

# Wallhack1.8k (ESP32-S3, L-LTF part = first 128 bytes): positions 6..31 and 33..58 are the
# 52 data/pilot subcarriers -26..-1, +1..+26 (DC at position 32), per the dataset readme.
WALLHACK_LLTF_POSITIONS = np.r_[6:32, 33:59]


def buf_to_complex(buf: np.ndarray) -> np.ndarray:
    """(N, 2K) int8/int16 raw buffer -> (N, K) complex64, using the (imag, real) byte order."""
    buf = np.asarray(buf)
    if buf.shape[-1] % 2:
        raise ValueError("CSI buffer length must be even")
    imag = buf[..., 0::2].astype(np.float32)
    real = buf[..., 1::2].astype(np.float32)
    return (real + 1j * imag).astype(np.complex64)


def detect_active_positions(amp: np.ndarray, rel_threshold: float = 0.05) -> np.ndarray:
    """Positions whose median amplitude is above ``rel_threshold`` x the overall median.

    Guard bands and DC carry (almost) zero energy in every packet, so this recovers the
    occupied subcarriers without hard-coding a chip-specific layout.
    """
    med = np.median(amp, axis=0)
    ref = np.median(med[med > 0]) if np.any(med > 0) else 0.0
    return np.flatnonzero(med > rel_threshold * ref)


def unwrap_u32_us(ts: np.ndarray) -> np.ndarray:
    """Unwrap a 32-bit microsecond counter (signed or unsigned) into seconds (float64)."""
    u = np.asarray(ts, dtype=np.int64) & 0xFFFFFFFF
    d = np.diff(u)
    d = np.where(d < -(1 << 31), d + (1 << 32), d)
    out = np.concatenate([[0], np.cumsum(d)]) + u[0]
    return out.astype(np.float64) * 1e-6
