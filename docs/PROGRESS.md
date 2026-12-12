# Progress

Last update: 2026-12-09 (E0).

## Stage overview

| stage | status |
|---|---|
| E0 Preparation (before boards arrive) | **done** — see below; laptop check pending (user on PC) |
| E1 First CSI through the wall | waiting for boards |
| E2 Second link + radar labels | waiting for boards and radars |
| E3 Recording protocol | — |
| E4 Models and evaluation | pipeline exists (tested on Wallhack1.8k) |
| E5 Real time + PLC | — |
| E6 S2 experiment | by agreement |
| E7 Portfolio | — |

## E0 — done

**Criterion:** TX and RX firmware build; tests pass; a simple classifier runs on Wallhack1.8k
with a split that never puts the same recording in train and test. **Met.**

- ESP-IDF v6.0.3 installed with EIM CLI v0.23.2 (`tools/setup_idf.ps1`, reproducible on the laptop).
- Firmware (`firmware/`):
  - `components/csi_link`: binary frames over USB-Serial/JTAG with CRC-32, logs redirected into
    frames, drop counters. `components/csi_radio`: Wi-Fi/ESP-NOW bring-up, Kconfig for band,
    channel, bandwidth, country (HR), TX power, TX MAC.
  - `tx`: ESP-NOW broadcast from an esp_timer at 100 Hz, payload = magic + tx_seq + TX time,
    1 Hz LED heartbeat, STATUS/HELLO frames.
  - `rx`: CSI callback → queue (32) → writer task → CSI frames; gains via `esp_csi_gain_ctrl`;
    LED toggles every 50 packets (≈1 Hz blink at full rate = placement check).
  - Clean build of both with `tools/build_firmware.ps1`: **0 warnings**; app 0xD9610 (TX) /
    0xD9470 (RX) bytes, 42 % of the 1.5 MB app partition free.
- Host (`host/`, package `csiwall`): protocol decoder + streaming parser, CSI conversion,
  Hampel filter, per-packet normalisation, uniform resampling, phase sanitisation, window
  features (variance, PCA, Doppler band powers incl. 0.1–0.5 Hz, subcarrier correlation,
  cross-link correlation), threshold + gradient-boosting models, grouped CV, metrics
  (F1, AUC, false alarms per empty hour, detection latency), `csiwall-decode` CLI.
- **Tests: 28 passed** (`pytest host`).
- Wallhack1.8k (`host/scripts/run_wallhack.py`, results in `docs/results/wallhack_e0/`):
  7411 windows (4 s, hop 1 s) from 44 recordings.

### Measured (Wallhack1.8k, public data — not our hardware)

| presence, protocol | model | F1 | AUC | false alarms / empty h |
|---|---|---|---|---|
| leave-one-setup-out (4 folds) | threshold on variance | 0.939 | 0.985 | 134 |
| leave-one-setup-out | gradient boosting | 0.982 | 0.997 | 52 |
| NLOS, cross-antenna (2 folds) | gradient boosting | 0.980 | 0.993 | 63 |
| random window split (**leaky**) | gradient boosting | 0.995 | 1.000 | n/a |

- Activity (empty / walk / walk+wave) macro-F1: 0.643 honest vs **0.833 leaky** → the random
  split inflates the 3-class result by 0.19. Walk vs walk+wave is what fails across setups.
- NLOS recall by room (1–5 brick walls): 1.00 / 0.99 / 0.84 / 0.96 / 1.00 — in this S1-like
  geometry (link passes through the rooms) walking is detected even behind 5 walls.
- Despite F1 ≈ 0.98, raw window decisions give ~50 false alarms per empty hour: unusable for
  switching a light. Post-processing (k-of-n / hysteresis) and FA/h must drive model choice.
- Dataset timing: 92 pkt/s effective, 1.3 % packet loss (id gaps) in NLOS-BQ-w1.
- Wallhack caveats: only one empty recording per setup (4 in total); the authors' official
  split is random by spectrogram (leaky); their loader pairs I/Q bytes off by one (verified in
  their `datasets.py`), ours follows Espressif's documented (imag, real) order.

## Decisions taken in E0 (with reasons)

- **ESP-IDF v6.0.3 instead of the newest 6.1.1** — the AGC/FFT gain readout library exists for
  C5 only up to IDF 6.0. Both versions officially support the C5 (stable since 6.0).
- **Binary framing instead of esp-csi's text CSV** — printf of ~120 numbers per packet in the
  Wi-Fi callback costs time and gives no integrity check; frames carry CRC-32 and every loss
  point has a counter.
- **TX power 16.5 dBm (Kconfig 68)** — EU 2.4 GHz limit is 20 dBm EIRP and the FPC antenna has
  2.8 dBi gain.
- **Default channel 11** (as in esp-csi) until a channel survey on site.
- Gradient boosting = scikit-learn `HistGradientBoostingClassifier` (no extra dependency).

## Open

- [ ] **Laptop**: run `tools\check_host.ps1` there (Wi-Fi card model; this PC has a Realtek
  8852CE, so no Intel CSI comparison from the PC), then `tools\setup_idf.ps1`, `tools\setup_python.ps1`.
- [ ] Router 2.4 GHz channel / channel survey → pick the fixed channel (can be done with an RX).
- [ ] On arrival: confirm XIAO USB is native USB-Serial/JTAG (VID 303A), CRC self-test passes on
  hardware (`crc_selftest` in HELLO), `rx_ctrl_len` and CSI length (expect 114 B for HT20).
- [ ] Included antenna: confirm band (needed for the 5 GHz experiment; a dual-band antenna may
  have to be bought — price/justification then).
- [ ] AGC compensation on the PC: decide from real data (gain steps vs amplitude jumps).
- [ ] Site details: wall material and room B layout, who uses room B and when (people, pets),
  schedule.
- [ ] Cabling (decided 2026-12-12). Recording laptop: ASUS TUF Gaming A16 (2× USB-A, 2× USB-C;
  exact model to confirm).
  - RX1 and RX2: USB-C data cables, about 1 m each.
  - TX: USB charger.
  - Nucleo: a single 5 m USB-A to mini-USB cable under the door (aliexpress item
    1005005618149423, "5m"); the measured run needs about 4 m. Fallback: the existing 1 m
    cable plus a 5 m passive extension (aliexpress item 1005005963906770).
  - RX cables: USB-C to USB-C, 1 m (aliexpress item 1005008819273807), into the laptop's
    USB-C ports, so a USB-A port stays free for the Nucleo.
  - Radar wiring: female-female Dupont wires (already owned).
- [ ] Radars to order:
  - HLK-LD2450 "KIT-A" from the Hi-Link store (aliexpress item 1005007254785237); it includes a
    4-wire cable with Dupont ends. A buyer reports misleading wire colours, so check the pinout
    against the datasheet before powering it.
  - HLK-LD2410C with pre-soldered pins (aliexpress item 1005007344762696).
- [ ] Professor's feedback on the proposal.

## Estimate for E1 (after the boards arrive)

- Software: ~4 h — multi-port logger (Parquet + JSON metadata, PC-clock sync), live view
  of amplitude per subcarrier and moving variance, quality report (pkt/s, loss).
- Hands-on: ~2 h — attach antennas, plug boards in for flashing (~15 min), place TX in room B
  and RX in room A (~20 min), 2 × 5 min recordings (empty, walking) + notes (~30 min), slack.
