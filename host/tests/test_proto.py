import struct

import pytest

from csiwall import proto
from csiwall.proto import CsiPacket, FrameParser, FrameType, crc32, encode_frame


def _csi_packet(seq: int = 7) -> CsiPacket:
    return CsiPacket(
        rx_seq=seq, tx_seq=1000 + seq, local_us=123456789012, rx_timestamp_us=4000000000,
        rssi=-61, noise_floor=-95, agc_gain=30, fft_gain=-3, channel=11, secondary_channel=0,
        rate=0x10, rx_format=2, sig_len=60, first_word_invalid=0, flags=0x07,
        src_mac="1a:c5:00:00:00:01", rx_ctrl=bytes(range(40)),
        csi=bytes((i * 7) & 0xFF for i in range(114)),
    )  # fmt: skip


def test_crc32_check_value():
    # Same check value the firmware self-test uses.
    assert crc32(b"123456789") == 0xCBF43926


def test_frame_roundtrip():
    payload = proto.encode_csi(_csi_packet())
    frames = FrameParser().feed(encode_frame(FrameType.CSI, payload))
    assert len(frames) == 1
    assert frames[0].ftype == FrameType.CSI
    assert proto.decode_csi(frames[0].payload) == _csi_packet()


def test_golden_frame_bytes():
    # Hand-built frame: guards against accidental layout changes on either side.
    frame = encode_frame(FrameType.LOG, b"hi")
    body = bytes([1, 0x03, 2, 0]) + b"hi"
    assert frame == b"\xa5\x5a" + body + struct.pack("<I", crc32(body))


def test_parser_skips_text_and_resyncs_across_chunks():
    f1 = encode_frame(FrameType.LOG, b"boot ok")
    f2 = encode_frame(FrameType.CSI, proto.encode_csi(_csi_packet(1)))
    stream = b"ESP-ROM:esp32c5\r\nrst:0x1\r\n" + f1 + b"garbage\xa5" + f2
    p = FrameParser(keep_noise=True)
    out = []
    for i in range(0, len(stream), 5):  # tiny chunks split frames and the sync word
        out += p.feed(stream[i : i + 5])
    assert [f.ftype for f in out] == [FrameType.LOG, FrameType.CSI]
    assert b"ESP-ROM" in bytes(p.noise)
    assert p.stats.frames == 2


def test_parser_rejects_corrupted_frame_and_keeps_next():
    good = encode_frame(FrameType.LOG, b"second")
    bad = bytearray(encode_frame(FrameType.LOG, b"first"))
    bad[8] ^= 0xFF  # flip a payload byte -> CRC mismatch
    p = FrameParser()
    out = p.feed(bytes(bad) + good)
    assert [f.payload for f in out] == [b"second"]
    assert p.stats.crc_errors >= 1


def test_status_and_hello_decoding():
    raw = proto.STATUS.pack(10, 100, 95, 1, 2, 90, 97, 0, 200000, 1, 11, -60, 0)
    st = proto.decode_status(raw)
    assert st.csi_cb_matched == 95 and st.role == 1 and st.last_rssi == -60
    assert proto.decode_hello(b'{"role":"rx","ch":11}') == {"role": "rx", "ch": 11}


def test_csi_length_mismatch_raises():
    payload = proto.encode_csi(_csi_packet())
    with pytest.raises(ValueError):
        proto.decode_csi(payload[:-1])


def test_oversized_payload_rejected():
    with pytest.raises(ValueError):
        encode_frame(FrameType.LOG, bytes(proto.MAX_PAYLOAD + 1))
