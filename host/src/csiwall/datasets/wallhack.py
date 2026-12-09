"""Loader for the public Wallhack1.8k dataset (Strohmayer & Kampel, Zenodo 13950918).

Layout: ``{LOS,NLOS}/{BQ,PIFA}/{b1,w1..w5,ww1..ww5}.csv``, one row per packet in the
esp-csi CSV format (ESP32-S3, 100 Hz). b = no presence (class 0, ~10 min), w = walking
(class 1), ww = walking + arm waving (class 2), ~2 min each. In NLOS, wN/wwN were recorded
in room N behind N brick walls.

Only the L-LTF part (first 128 bytes, 52 usable subcarriers) is used, as recommended by
the dataset authors. Note: the authors' own loader pairs bytes (2i, 2i-1), i.e. the real
part of subcarrier i with the imaginary part of subcarrier i-1 (off by one byte with
respect to Espressif's documented (imag, real) order). This loader follows the
documentation; amplitude features are only mildly affected either way.
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

from ..csi import WALLHACK_LLTF_POSITIONS, buf_to_complex, unwrap_u32_us
from ..recording import Labels, LinkData, Recording

SETUPS = (("LOS", "BQ"), ("LOS", "PIFA"), ("NLOS", "BQ"), ("NLOS", "PIFA"))
CLASS_NAMES = {0: "empty", 1: "walk", 2: "walk+wave"}
_NAME_RE = re.compile(r"^(b|w|ww)(\d)$")
_CSI_BYTES = 256  # L-LTF (128) + HT-LTF (128) on ESP32-S3
_LLTF_BYTES = 128


def parse_csv(path: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (t seconds from device clock, L-LTF amplitude (N, 52), rssi (N,))."""
    df = pd.read_csv(path, usecols=["local_timestamp", "rssi", "len", "data"])
    df = df[df["len"] == _CSI_BYTES]
    bufs = np.empty((len(df), _LLTF_BYTES), dtype=np.int16)
    keep = np.ones(len(df), dtype=bool)
    for i, s in enumerate(df["data"].to_numpy()):
        v = np.array(s[1:-1].split(","), dtype=np.int16)
        if len(v) != _CSI_BYTES:
            keep[i] = False
            continue
        bufs[i] = v[:_LLTF_BYTES]
    bufs = bufs[keep]
    t = unwrap_u32_us(df["local_timestamp"].to_numpy()[keep])
    rssi = df["rssi"].to_numpy()[keep].astype(np.float32)
    csi = buf_to_complex(bufs)[:, WALLHACK_LLTF_POSITIONS]
    return t - t[0], np.abs(csi).astype(np.float32), rssi


def load_recording(csv_path: Path, cache_dir: Path | None = None) -> Recording:
    csv_path = Path(csv_path)
    antenna = csv_path.parent.name
    scenario = csv_path.parent.parent.name
    m = _NAME_RE.match(csv_path.stem)
    if not m:
        raise ValueError(f"unexpected file name {csv_path.name}")
    kind, num = m.group(1), int(m.group(2))
    label = {"b": 0, "w": 1, "ww": 2}[kind]
    rec_id = f"{scenario}-{antenna}-{csv_path.stem}"

    cached = cache_dir / f"{rec_id}.npz" if cache_dir else None
    if cached and cached.exists():
        z = np.load(cached)
        t, amp, rssi = z["t"], z["amp"], z["rssi"]
    else:
        t, amp, rssi = parse_csv(csv_path)
        if cached:
            cached.parent.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(cached, t=t, amp=amp, rssi=rssi)

    meta = {
        "scenario": scenario,
        "antenna": antenna,
        "setup": f"{scenario}-{antenna}",
        "activity": CLASS_NAMES[label],
        # NLOS: recording number = room behind that many walls; LOS: repetition index
        "room": num if (scenario == "NLOS" and label > 0) else 0,
    }
    return Recording(rec_id, {"csi": LinkData(t, amp, rssi)}, Labels.constant(label), meta)


def find_csvs(root: Path) -> list[Path]:
    root = Path(root)
    out = []
    for scenario, antenna in SETUPS:
        d = root / scenario / antenna
        out += sorted(p for p in d.glob("*.csv") if _NAME_RE.match(p.stem))
    if not out:
        raise FileNotFoundError(f"no Wallhack1.8k CSVs under {root}")
    return out


def load_all(root: Path, cache_dir: Path | None = None) -> list[Recording]:
    return [load_recording(p, cache_dir) for p in find_csvs(root)]
