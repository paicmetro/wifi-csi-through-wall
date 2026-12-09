"""In-memory representation shared by datasets, features and evaluation."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class LinkData:
    """One TX->RX link: per-packet time (s, PC or device clock) and amplitude per subcarrier."""

    t: np.ndarray  # (N,) float64, seconds, increasing
    amp: np.ndarray  # (N, K) float32
    rssi: np.ndarray | None = None  # (N,) dBm

    def __post_init__(self) -> None:
        if len(self.t) != len(self.amp):
            raise ValueError("t and amp must have the same length")


@dataclass
class Labels:
    """Step-function labels: value ``v[i]`` holds from ``t[i]`` until ``t[i+1]``."""

    t: np.ndarray
    v: np.ndarray

    @classmethod
    def constant(cls, value: int, t0: float = -np.inf) -> Labels:
        return cls(np.array([t0]), np.array([value]))

    def at(self, times: np.ndarray) -> np.ndarray:
        idx = np.searchsorted(self.t, times, side="right") - 1
        out = self.v[np.clip(idx, 0, len(self.v) - 1)].copy()
        if np.issubdtype(out.dtype, np.integer):
            out = np.where(idx < 0, -1, out)
        return out


@dataclass
class Recording:
    rec_id: str
    links: dict[str, LinkData]
    labels: Labels
    meta: dict = field(default_factory=dict)
