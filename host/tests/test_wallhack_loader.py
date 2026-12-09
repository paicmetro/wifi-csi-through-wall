import numpy as np

from csiwall.datasets.wallhack import CLASS_NAMES, find_csvs, load_recording


def _write_csv(path, n=50, ts0=2**31 - 200_000):
    """Minimal file in the Wallhack/esp-csi CSV layout (only the columns the loader reads)."""
    rows = ["type,id,mac,rssi,local_timestamp,len,data,class"]
    for i in range(n):
        ts = ts0 + i * 10_000
        ts = ts - 2**32 if ts >= 2**31 else ts  # printed as signed int32, wraps mid-file
        buf = [0] * 256
        for p in list(range(6, 32)) + list(range(33, 59)):
            buf[2 * p], buf[2 * p + 1] = 3, 4  # imag 3, real 4 -> |H| = 5
        data = '"[' + ",".join(map(str, buf)) + ']"'
        rows.append(f"CSI_DATA,{i},1a:00:00:00:00:00,-60,{ts},256,{data},1")
    path.write_text("\n".join(rows) + "\n")


def test_load_recording_parses_amplitude_time_and_meta(tmp_path):
    d = tmp_path / "NLOS" / "BQ"
    d.mkdir(parents=True)
    _write_csv(d / "w3.csv")
    rec = load_recording(d / "w3.csv", cache_dir=tmp_path / "cache")
    link = rec.links["csi"]
    assert link.amp.shape == (50, 52)
    np.testing.assert_allclose(link.amp, 5.0)
    np.testing.assert_allclose(np.diff(link.t), 0.01, atol=1e-9)  # survives the int32 wrap
    assert rec.rec_id == "NLOS-BQ-w3"
    assert rec.meta == {
        "scenario": "NLOS", "antenna": "BQ", "setup": "NLOS-BQ", "activity": "walk", "room": 3,
    }  # fmt: skip
    assert rec.labels.at(np.array([1.0]))[0] == 1
    # second load comes from the cache and is identical
    rec2 = load_recording(d / "w3.csv", cache_dir=tmp_path / "cache")
    np.testing.assert_array_equal(rec2.links["csi"].amp, link.amp)


def test_find_csvs_and_class_names(tmp_path):
    for sc, ant in (("LOS", "BQ"), ("LOS", "PIFA"), ("NLOS", "BQ"), ("NLOS", "PIFA")):
        d = tmp_path / sc / ant
        d.mkdir(parents=True)
        _write_csv(d / "b1.csv", n=5)
        (d / "notes.csv").write_text("x\n")  # ignored
    assert len(find_csvs(tmp_path)) == 4
    assert CLASS_NAMES[0] == "empty"
