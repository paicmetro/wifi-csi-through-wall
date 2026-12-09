"""Quick look at what a board sends: decode frames from a serial port or a raw dump.

    csiwall-decode --port COM7 --seconds 10            # live, prints HELLO/LOG and a summary
    csiwall-decode --port COM7 --seconds 60 --save dump.bin
    csiwall-decode --file dump.bin

The full multi-port logger with session storage comes in stage E1/E2; this tool is for
bring-up and debugging.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from pathlib import Path

from .. import proto
from ..proto import FrameParser, FrameType


def _summarise(frames: list[proto.Frame], duration_s: float, parser: FrameParser) -> None:
    kinds = Counter(FrameType(f.ftype).name if f.ftype in FrameType._value2member_map_ else
                    f"0x{f.ftype:02x}" for f in frames)  # fmt: skip
    print(f"\n--- {duration_s:.1f} s, frames: {dict(kinds)}, parser: {parser.stats}")
    csi = [proto.decode_csi(f.payload) for f in frames if f.ftype == FrameType.CSI]
    if csi:
        n = len(csi)
        rx_gaps = sum(max(0, b.rx_seq - a.rx_seq - 1) for a, b in zip(csi, csi[1:], strict=False))
        valid = [p for p in csi if p.tx_seq_valid]
        tx_span = valid[-1].tx_seq - valid[0].tx_seq + 1 if valid else 0
        air_loss = 1 - len(valid) / tx_span if tx_span else float("nan")
        span_s = (csi[-1].local_us - csi[0].local_us) / 1e6 or float("nan")
        rssi = [p.rssi for p in csi]
        print(f"CSI packets: {n}, rate {n / span_s:.1f}/s (device clock), csi_len {csi[0].csi_len}")
        print(
            f"loss on air (tx_seq gaps): {air_loss:.2%}, dropped inside RX (rx_seq gaps): {rx_gaps}"
        )
        print(f"rssi mean {sum(rssi) / n:.1f} dBm, min {min(rssi)}, max {max(rssi)}; "
              f"gain fields valid: {csi[0].gain_valid}")  # fmt: skip


def _print_frame(f: proto.Frame) -> None:
    if f.ftype == FrameType.LOG:
        print("LOG  ", proto.decode_log(f.payload))
    elif f.ftype == FrameType.HELLO:
        print("HELLO", proto.decode_hello(f.payload))
    elif f.ftype == FrameType.STATUS:
        s = proto.decode_status(f.payload)
        print(f"STAT  matched={s.csi_cb_matched} qdrop={s.queue_drops} "
              f"linkdrop={s.link_drops} espnow={s.espnow_ok} rssi={s.last_rssi}")  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--port", help="serial port, e.g. COM7")
    src.add_argument("--file", type=Path, help="raw byte dump to decode")
    ap.add_argument("--seconds", type=float, default=10.0)
    ap.add_argument("--save", type=Path, help="also write the raw bytes to this file")
    ap.add_argument("--quiet", action="store_true", help="only print the summary")
    args = ap.parse_args(argv)

    parser = FrameParser(keep_noise=True)
    frames: list[proto.Frame] = []
    t0 = time.monotonic()
    if args.file:
        data = args.file.read_bytes()
        frames = parser.feed(data)
        duration = float("nan")
    else:
        import serial  # pyserial

        out = args.save.open("wb") if args.save else None
        # USB-Serial/JTAG ignores the baud rate; a value is still required by the API.
        with serial.Serial(args.port, 921600, timeout=0.1) as ser:
            while time.monotonic() - t0 < args.seconds:
                chunk = ser.read(4096)
                if not chunk:
                    continue
                if out:
                    out.write(chunk)
                new = parser.feed(chunk)
                if not args.quiet:
                    for f in new:
                        _print_frame(f)
                frames += new
        if out:
            out.close()
        duration = time.monotonic() - t0
    if parser.noise:
        print("--- non-frame bytes (first 400):")
        print(bytes(parser.noise[:400]).decode("ascii", errors="replace"))
    _summarise(frames, duration, parser)
    return 0


if __name__ == "__main__":
    sys.exit(main())
