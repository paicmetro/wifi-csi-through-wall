"""Binary serial protocol shared with the ESP32-C5 firmware (see docs/protocol.md).

Frame layout::

    A5 5A | ver u8 | type u8 | len u16 | payload[len] | crc32 u32

The CRC is zlib's CRC-32 over ``ver .. payload``. The parser is a streaming state
machine: feed it arbitrary chunks of bytes, it yields complete, CRC-checked frames and
counts everything it had to skip.
"""

from __future__ import annotations

import json
import struct
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import IntEnum

SYNC = b"\xa5\x5a"
PROTO_VERSION = 1
MAX_PAYLOAD = 1024
_HDR = struct.Struct("<BBH")  # version, type, length (after the sync bytes)
_CRC = struct.Struct("<I")
HEADER_LEN = len(SYNC) + _HDR.size  # 6
OVERHEAD = HEADER_LEN + _CRC.size  # 10


class FrameType(IntEnum):
    CSI = 0x01
    STATUS = 0x02
    LOG = 0x03
    HELLO = 0x04


def crc32(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def encode_frame(ftype: int, payload: bytes, version: int = PROTO_VERSION) -> bytes:
    if len(payload) > MAX_PAYLOAD:
        raise ValueError(f"payload too long: {len(payload)} > {MAX_PAYLOAD}")
    body = _HDR.pack(version, ftype, len(payload)) + payload
    return SYNC + body + _CRC.pack(crc32(body))


@dataclass(slots=True)
class Frame:
    ftype: int
    payload: bytes
    version: int = PROTO_VERSION


@dataclass(slots=True)
class ParserStats:
    frames: int = 0
    crc_errors: int = 0
    bad_length: int = 0
    bad_version: int = 0
    skipped_bytes: int = 0


@dataclass
class FrameParser:
    """Incremental frame parser. Bytes that are not part of a valid frame are skipped.

    ``noise`` collects skipped bytes (e.g. bootloader text) so a CLI can show them;
    it is capped to avoid unbounded growth.
    """

    keep_noise: bool = False
    noise_cap: int = 1 << 16
    stats: ParserStats = field(default_factory=ParserStats)
    _buf: bytearray = field(default_factory=bytearray)
    noise: bytearray = field(default_factory=bytearray)

    def _skip(self, n: int) -> None:
        if self.keep_noise and len(self.noise) < self.noise_cap:
            self.noise += self._buf[:n]
        del self._buf[:n]
        self.stats.skipped_bytes += n

    def feed(self, data: bytes) -> list[Frame]:
        """Append ``data`` and return every complete frame now available (eager, not lazy)."""
        self._buf += data
        return list(self._drain())

    def _drain(self) -> Iterator[Frame]:
        while True:
            idx = self._buf.find(SYNC)
            if idx < 0:
                # keep a trailing 0xA5 that might be the first half of a sync word
                keep = 1 if self._buf[-1:] == SYNC[:1] else 0
                if len(self._buf) - keep > 0:
                    self._skip(len(self._buf) - keep)
                return
            if idx > 0:
                self._skip(idx)
            if len(self._buf) < HEADER_LEN:
                return
            version, ftype, length = _HDR.unpack_from(self._buf, 2)
            if version != PROTO_VERSION:
                self.stats.bad_version += 1
                self._skip(1)
                continue
            if length > MAX_PAYLOAD:
                self.stats.bad_length += 1
                self._skip(1)
                continue
            total = HEADER_LEN + length + _CRC.size
            if len(self._buf) < total:
                return
            body = bytes(self._buf[2 : HEADER_LEN + length])
            (crc_rx,) = _CRC.unpack_from(self._buf, HEADER_LEN + length)
            if crc_rx != crc32(body):
                # false sync or corrupted frame: resynchronise one byte later
                self.stats.crc_errors += 1
                self._skip(1)
                continue
            payload = bytes(self._buf[HEADER_LEN : HEADER_LEN + length])
            del self._buf[:total]
            self.stats.frames += 1
            yield Frame(ftype=ftype, payload=payload, version=version)


# --------------------------------------------------------------------------- payloads

CSI_HEADER = struct.Struct("<IIQIbbBbBBBBHBB6sBH")
assert CSI_HEADER.size == 41

STATUS = struct.Struct("<QIIIIIIIIBBbB")
assert STATUS.size == 44

ESPNOW_PAYLOAD = struct.Struct("<IIQ")
ESPNOW_MAGIC = 0x43535431  # "CST1"

FLAG_GAIN_VALID = 0x01
FLAG_TXSEQ_VALID = 0x02
FLAG_CSI_VALID = 0x04


@dataclass(slots=True)
class CsiPacket:
    rx_seq: int
    tx_seq: int
    local_us: int
    rx_timestamp_us: int
    rssi: int
    noise_floor: int
    agc_gain: int
    fft_gain: int
    channel: int
    secondary_channel: int
    rate: int
    rx_format: int
    sig_len: int
    first_word_invalid: int
    flags: int
    src_mac: str
    rx_ctrl: bytes
    csi: bytes  # raw int8 buffer, (imag, real) pairs

    @property
    def gain_valid(self) -> bool:
        return bool(self.flags & FLAG_GAIN_VALID)

    @property
    def tx_seq_valid(self) -> bool:
        return bool(self.flags & FLAG_TXSEQ_VALID)


def mac_to_str(mac: bytes) -> str:
    return ":".join(f"{b:02x}" for b in mac)


def decode_csi(payload: bytes) -> CsiPacket:
    if len(payload) < CSI_HEADER.size:
        raise ValueError("CSI payload shorter than header")
    f = CSI_HEADER.unpack_from(payload, 0)  # 18 fields; "6s" is one field
    rx_ctrl_len, csi_len = f[16], f[17]
    end = CSI_HEADER.size + rx_ctrl_len + csi_len
    if end != len(payload):
        raise ValueError(f"CSI payload length mismatch: header says {end}, got {len(payload)}")
    off = CSI_HEADER.size
    return CsiPacket(
        rx_seq=f[0],
        tx_seq=f[1],
        local_us=f[2],
        rx_timestamp_us=f[3],
        rssi=f[4],
        noise_floor=f[5],
        agc_gain=f[6],
        fft_gain=f[7],
        channel=f[8],
        secondary_channel=f[9],
        rate=f[10],
        rx_format=f[11],
        sig_len=f[12],
        first_word_invalid=f[13],
        flags=f[14],
        src_mac=mac_to_str(f[15]),
        rx_ctrl=payload[off : off + rx_ctrl_len],
        csi=payload[off + rx_ctrl_len : end],
    )


def encode_csi(p: CsiPacket) -> bytes:
    """Inverse of :func:`decode_csi`; used by tests and by the replay/simulator tools."""
    mac = bytes(int(x, 16) for x in p.src_mac.split(":"))
    hdr = CSI_HEADER.pack(
        p.rx_seq, p.tx_seq, p.local_us, p.rx_timestamp_us, p.rssi, p.noise_floor,
        p.agc_gain, p.fft_gain, p.channel, p.secondary_channel, p.rate, p.rx_format,
        p.sig_len, p.first_word_invalid, p.flags, mac, len(p.rx_ctrl), len(p.csi),
    )  # fmt: skip
    return hdr + p.rx_ctrl + p.csi


@dataclass(slots=True)
class StatusPacket:
    local_us: int
    csi_cb_total: int
    csi_cb_matched: int
    queue_drops: int
    link_drops: int
    frames_sent: int
    espnow_ok: int
    espnow_err: int
    free_heap: int
    role: int
    channel: int
    last_rssi: int


def decode_status(payload: bytes) -> StatusPacket:
    f = STATUS.unpack(payload)
    return StatusPacket(*f[:12])


def decode_hello(payload: bytes) -> dict:
    return json.loads(payload.decode("utf-8"))


def decode_log(payload: bytes) -> str:
    return payload.decode("utf-8", errors="replace").rstrip("\r\n")
