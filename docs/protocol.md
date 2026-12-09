# Serial protocol: ESP32-C5 → PC (v1)

Every message the firmware sends over USB is a binary frame. Anything between frames
(bootloader text, panic dumps) is treated as noise by the parser and can be shown as raw text.

## Frame

| offset | size | field                                                              |
|-------:|-----:|--------------------------------------------------------------------|
| 0      | 2    | sync `0xA5 0x5A` (never occurs in ASCII log text)                  |
| 2      | 1    | protocol version, currently `1`                                     |
| 3      | 1    | frame type (table below)                                           |
| 4      | 2    | payload length `N`, little-endian, `N ≤ 1024`                       |
| 6      | N    | payload                                                            |
| 6+N    | 4    | CRC-32 (zlib/IEEE 802.3, little-endian) over bytes `2 … 6+N-1`      |

Check value: CRC-32 of ASCII `123456789` is `0xCBF43926`. The firmware runs this self-test at
boot and reports the result in the HELLO frame (`crc_selftest`).

| type   | name   | payload                                           |
|--------|--------|---------------------------------------------------|
| `0x01` | CSI    | binary, see below (RX only)                       |
| `0x02` | STATUS | binary counters, once per second                  |
| `0x03` | LOG    | UTF-8 text of one `ESP_LOG*` line                 |
| `0x04` | HELLO  | UTF-8 JSON with device and configuration info, at boot and every 10 s |

All multi-byte integers are little-endian.

## CSI payload (type `0x01`)

Fixed 41-byte header, then the raw `wifi_pkt_rx_ctrl_t` bytes, then the raw CSI buffer.

| offset | type     | field                | meaning |
|-------:|----------|----------------------|---------|
| 0      | u32      | `rx_seq`             | counter of CSI frames this RX produced; a gap = drop inside the RX |
| 4      | u32      | `tx_seq`             | counter carried in the ESP-NOW payload; a gap = packet lost on air (or filtered) |
| 8      | u64      | `local_us`           | `esp_timer_get_time()` in the CSI callback |
| 16     | u32      | `rx_timestamp_us`    | `rx_ctrl.timestamp` (MAC timer, wraps at 2³²) |
| 20     | i8       | `rssi`               | dBm |
| 21     | i8       | `noise_floor`        | dBm |
| 22     | u8       | `agc_gain`           | from `esp_csi_gain_ctrl_get_rx_gain()`; 0 if unavailable |
| 23     | i8       | `fft_gain`           | idem |
| 24     | u8       | `channel`            | primary channel |
| 25     | u8       | `secondary_channel`  | 0 none, 1 above, 2 below |
| 26     | u8       | `rate`               | PHY rate code from rx_ctrl |
| 27     | u8       | `rx_format`          | `rx_ctrl.cur_bb_format` (0 11b, 1 11g/a, 2 HT, 3 VHT, 4 HE-SU …) |
| 28     | u16      | `sig_len`            | PSDU length |
| 30     | u8       | `first_word_invalid` | from `wifi_csi_info_t` |
| 31     | u8       | `flags`              | bit0 gain fields valid, bit1 `tx_seq` valid, bit2 `rx_channel_estimate_info_vld` (CSI valid) |
| 32     | u8[6]    | `src_mac`            | transmitter MAC |
| 38     | u8       | `rx_ctrl_len`        | `sizeof(wifi_pkt_rx_ctrl_t)` on this chip/IDF |
| 39     | u16      | `csi_len`            | bytes of CSI that follow the rx_ctrl blob |
| 41     | u8[…]    | `rx_ctrl`            | raw struct, kept so nothing is lost; decoded on the PC only if needed |
| 41+R   | i8[…]    | `csi`                | raw CSI buffer, pairs of (imaginary, real) per subcarrier, as documented by Espressif |

## STATUS payload (type `0x02`), 44 bytes

| offset | type | field |
|-------:|------|-------|
| 0  | u64 | `local_us` |
| 8  | u32 | `csi_cb_total` (all CSI callbacks, any source) |
| 12 | u32 | `csi_cb_matched` (from the configured TX MAC) |
| 16 | u32 | `queue_drops` (callback could not enqueue) |
| 20 | u32 | `link_drops` (USB write timed out) |
| 24 | u32 | `frames_sent` |
| 28 | u32 | `espnow_ok` (TX: send callbacks with success; RX: ESP-NOW receive callbacks from TX) |
| 32 | u32 | `espnow_err` (TX: send errors) |
| 36 | u32 | `free_heap` |
| 40 | u8  | `role` (0 TX, 1 RX) |
| 41 | u8  | `channel` |
| 42 | i8  | `last_rssi` |
| 43 | u8  | reserved |

## ESP-NOW payload (TX → RX)

| offset | type | field |
|-------:|------|-------|
| 0 | u32 | magic `0x43535431` ("CST1") |
| 4 | u32 | `tx_seq` |
| 8 | u64 | TX `esp_timer_get_time()` at send |

The RX checks the magic before trusting `tx_seq` (flag bit1).
