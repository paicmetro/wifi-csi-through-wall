import numpy as np

from csiwall.csi import buf_to_complex, detect_active_positions, unwrap_u32_us
from csiwall.preprocess import hampel, normalize_per_packet, resample_uniform, sanitize_phase


def test_buf_to_complex_uses_imag_real_order():
    buf = np.array([[3, 4, -1, 2]], dtype=np.int8)  # (imag=3, real=4), (imag=-1, real=2)
    c = buf_to_complex(buf)
    np.testing.assert_allclose(c, [[4 + 3j, 2 - 1j]])


def test_detect_active_positions_finds_guards_and_dc():
    rng = np.random.default_rng(0)
    amp = np.abs(rng.normal(10, 1, (200, 64)))
    amp[:, :6] = 0
    amp[:, 32] = 0
    amp[:, 59:] = 0
    assert detect_active_positions(amp).tolist() == list(range(6, 32)) + list(range(33, 59))


def test_unwrap_u32_us_handles_signed_wrap():
    # int32 timestamps as printed by esp-csi wrap from +2^31-1 to -2^31
    raw = np.array([2**31 - 20_000, 2**31 - 10_000, -(2**31) + 0, -(2**31) + 10_000])
    t = unwrap_u32_us(raw)
    np.testing.assert_allclose(np.diff(t), [0.01, 0.01, 0.01])


def test_hampel_removes_spike_keeps_quantised_signal():
    rng = np.random.default_rng(1)
    x = np.round(10 + rng.normal(0, 0.4, (500, 3))).astype(np.float32)  # int-like, MAD often 0
    x[250, 1] = 40.0
    y = hampel(x, window=7, n_sigmas=3)
    assert y[250, 1] < 15
    # untouched elsewhere: at most a few quantisation steps changed
    changed = np.mean(y != x)
    assert changed < 0.02


def test_hampel_keeps_slow_motion():
    t = np.arange(1000) / 100
    x = (10 + 2 * np.sin(2 * np.pi * 0.5 * t))[:, None].astype(np.float32)
    np.testing.assert_allclose(hampel(x), x, atol=1e-5)


def test_normalize_per_packet_removes_common_gain():
    base = np.array([[1.0, 2.0, 3.0]])
    amp = np.vstack([base, 4 * base])
    n = normalize_per_packet(amp)
    np.testing.assert_allclose(n[0], n[1])


def test_resample_uniform_linear():
    t = np.array([0.0, 0.015, 0.02, 0.04])
    x = np.array([[0.0], [1.5], [2.0], [4.0]], dtype=np.float32)  # x = 100 * t
    g, y = resample_uniform(t, x, fs=100)
    np.testing.assert_allclose(g, [0.0, 0.01, 0.02, 0.03, 0.04])
    np.testing.assert_allclose(y[:, 0], [0, 1, 2, 3, 4], atol=1e-5)


def test_sanitize_phase_removes_linear_term():
    k = np.r_[-28:0, 1:29]
    rng = np.random.default_rng(2)
    true = 0.3 * np.sin(k / 5.0)  # non-linear part that motion would change
    slopes = rng.uniform(-0.3, 0.3, 50)[:, None]
    offs = rng.uniform(-np.pi, np.pi, 50)[:, None]
    csi = np.exp(1j * (true[None, :] + slopes * k + offs))
    out = sanitize_phase(csi, k)
    # what remains equals the non-linear part minus its own linear fit, for every packet
    A = np.stack([k, np.ones_like(k)], axis=1).astype(float)
    resid = true - A @ np.linalg.lstsq(A, true, rcond=None)[0]
    np.testing.assert_allclose(out, np.broadcast_to(resid, out.shape), atol=1e-4)
