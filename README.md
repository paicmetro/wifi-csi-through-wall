# Through-wall presence sensing with ESP32-C5 Wi-Fi CSI

[![CI](https://github.com/paicmetro/wifi-csi-through-wall/actions/workflows/ci.yml/badge.svg)](https://github.com/paicmetro/wifi-csi-through-wall/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![ESP-IDF v6.0.3](https://img.shields.io/badge/ESP--IDF-v6.0.3-red)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)

Detects people in the next room from Wi-Fi channel state information (CSI): presence and motion,
a person sitting still (breathing), a rough count (0 / 1 / 2+) and the zone in the room.
One ESP32-C5 transmits ESP-NOW packets through the observed room, two ESP32-C5 receivers on the
other side of the wall stream CSI to a PC, and a Python service publishes the room state over
Modbus TCP to a soft-PLC that switches a light. Two 24 GHz radars, read by an STM32, provide
labels during recording only.

> **Status: stage E0 (preparation).** Firmware builds, the processing and evaluation pipeline is
> tested on a public through-wall dataset. No measurements on our own hardware yet — the results
> below are about the pipeline, not about this system.

## System

```
 room B (observed)                 wall                 room A (measuring)
 ┌──────────────────────┐           ║           ┌──────────────────────────────┐
 │ TX  ESP32-C5         │  ESP-NOW  ║           │ RX1 ESP32-C5 ──USB──┐        │
 │ 100 pkt/s, HT20      │ ~~~~~~~~~~╫~~~~~~~~~> │ RX2 ESP32-C5 ──USB──┤        │
 │                      │           ║           │                     ▼        │
 │ LD2450 + LD2410C ────┼── STM32 ──╫──────────>│ PC: csiwall ── Modbus TCP ──>│ soft-PLC
 │ (labels only)        │           ║           │                              │ (light)
 └──────────────────────┘           ║           └──────────────────────────────┘
```

| part | role |
|---|---|
| 3× Seeed XIAO ESP32-C5 | 1 TX (ESP-NOW broadcast), 2 RX (CSI over USB) |
| STM32 Nucleo-L476RG | reads both radars over UART + DMA, timestamps, forwards to the PC |
| HLK-LD2450, HLK-LD2410C | 24 GHz radars as reference labels (positions, still presence) |
| PC, Python | acquisition, features, models, evaluation, real-time service, Modbus TCP |
| CODESYS Control Win | soft-PLC: occupancy coil → light with off-delay, HMI |

## Why the evaluation is strict

Neighbouring CSI windows are almost identical, so a random train/test split by window measures
memorisation. All results here keep each recording (later: each day) entirely on one side of
the split. On the public Wallhack1.8k dataset the difference is visible already:

| task (Wallhack1.8k, gradient boosting) | honest split | random window split (leaky) |
|---|---|---|
| presence F1 | 0.982 | 0.995 |
| empty / walk / walk+wave macro-F1 | 0.643 | 0.833 |

Presence F1 is high, yet the raw detector raises ~50 false alarms per hour of empty room, which
is why false alarms per hour is a headline metric here. Details and figures:
[docs/results/wallhack_e0](docs/results/wallhack_e0/summary.md).

## Roadmap

| stage | content | status |
|---|---|---|
| E0 | toolchain, firmware skeleton, processing + evaluation pipeline on public data | done |
| E1 | first CSI through the wall, live view, packet rate and loss | next |
| E2 | second receiver, STM32 radar hub, synchronised logging | |
| E3 | scripted recordings over several days + empty-room night | |
| E4 | threshold → gradient boosting → small 1D-CNN, leave-one-day-out | |
| E5 | real-time service, Modbus TCP, CODESYS light control, latency | |
| E6 | all devices on one side of the wall (side experiment) | |
| E7 | results, limitations, demo | |

Current state and measured numbers: [docs/PROGRESS.md](docs/PROGRESS.md).

## Repository

```
firmware/
  components/csi_link   binary framed link over USB (CRC-32), logs as frames
  components/csi_radio  Wi-Fi / ESP-NOW bring-up shared by TX and RX
  tx/                   ESP-NOW broadcaster, 100 pkt/s
  rx/                   CSI capture -> queue -> USB writer
  stm32-radar-hub/      Nucleo-L476RG: LD2450 + LD2410C over UART/DMA (stage E2)
host/                   Python package `csiwall`: decoding, features, models, evaluation
docs/                   serial protocol, progress, results
tools/                  setup and build scripts (Windows / PowerShell)
```

## Quick start (Windows)

```powershell
tools\setup_idf.ps1        # ESP-IDF v6.0.3 for ESP32-C5 via Espressif's EIM
tools\setup_python.ps1     # Python venv + tests
tools\build_firmware.ps1   # build TX and RX
tools\idf.ps1 rx -p COM7 flash
.venv\Scripts\csiwall-decode --port COM7 --seconds 10
```

Serial protocol: [docs/protocol.md](docs/protocol.md).

## Data and privacy

Recordings are made only in the author's flat with the consent of everyone living there; nothing
is aimed at neighbours. Raw recordings reveal daily routines and are not published; a shortened,
anonymised sample will be.

Public data used: Wallhack1.8k (Strohmayer & Kampel, https://zenodo.org/records/13950918),
not redistributed here.

## License

[MIT](LICENSE) © 2026 Fran Ostojić
