/*
 * csi_link: framed binary link to the PC over the USB-Serial/JTAG port.
 *
 * Frame: A5 5A | ver u8 | type u8 | len u16 | payload | crc32 u32  (see docs/protocol.md)
 * All ESP_LOG output is redirected into LOG frames so that text and binary never
 * interleave inside a frame.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

#define CSI_LINK_PROTO_VERSION 1
#define CSI_LINK_MAX_PAYLOAD   1024

typedef enum {
    CSI_FRAME_CSI    = 0x01,
    CSI_FRAME_STATUS = 0x02,
    CSI_FRAME_LOG    = 0x03,
    CSI_FRAME_HELLO  = 0x04,
} csi_frame_type_t;

/* zlib-compatible CRC-32 (IEEE 802.3, reflected, init/xorout 0xFFFFFFFF). */
uint32_t csi_link_crc32(uint32_t crc, const void *data, size_t len);

/* Returns true if CRC-32("123456789") == 0xCBF43926. */
bool csi_link_crc_selftest(void);

/* Install the USB-Serial/JTAG driver and redirect ESP_LOG into LOG frames. */
esp_err_t csi_link_init(void);

/*
 * Encode and send one frame. Never blocks longer than `timeout_ms`.
 * Returns ESP_OK, ESP_ERR_TIMEOUT (dropped; counted) or ESP_ERR_INVALID_SIZE.
 */
esp_err_t csi_link_send(csi_frame_type_t type, const void *payload, size_t len, uint32_t timeout_ms);

/* Number of frames dropped because the host was not reading fast enough. */
uint32_t csi_link_drops(void);
uint32_t csi_link_frames_sent(void);

/* Little-endian writers used to build payloads byte by byte (no struct packing assumptions). */
static inline uint8_t *csi_put_u8(uint8_t *p, uint8_t v)   { *p++ = v; return p; }
static inline uint8_t *csi_put_u16(uint8_t *p, uint16_t v) { *p++ = v; *p++ = v >> 8; return p; }
static inline uint8_t *csi_put_u32(uint8_t *p, uint32_t v)
{
    for (int i = 0; i < 4; i++) { *p++ = (uint8_t)(v >> (8 * i)); }
    return p;
}
static inline uint8_t *csi_put_u64(uint8_t *p, uint64_t v)
{
    for (int i = 0; i < 8; i++) { *p++ = (uint8_t)(v >> (8 * i)); }
    return p;
}

#ifdef __cplusplus
}
#endif
