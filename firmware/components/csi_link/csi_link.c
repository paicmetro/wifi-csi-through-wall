/*
 * csi_link: framed binary link to the PC over the USB-Serial/JTAG port.
 */
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#include "csi_link.h"
#include "driver/usb_serial_jtag.h"
#include "driver/usb_serial_jtag_vfs.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"

#define LINK_TX_BUFFER   (16 * 1024)
#define LINK_RX_BUFFER   256
#define LOG_LINE_MAX     256

static SemaphoreHandle_t s_lock;
static volatile uint32_t s_drops;
static volatile uint32_t s_sent;
static uint8_t s_frame[CSI_LINK_MAX_PAYLOAD + 10];

uint32_t csi_link_crc32(uint32_t crc, const void *data, size_t len)
{
    /* Bitwise reflected CRC-32, poly 0xEDB88320. ~30 kB/s of payload is far below its cost. */
    const uint8_t *p = (const uint8_t *)data;
    crc = ~crc;
    while (len--) {
        crc ^= *p++;
        for (int k = 0; k < 8; k++) {
            crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1u)));
        }
    }
    return ~crc;
}

bool csi_link_crc_selftest(void)
{
    static const char check[] = "123456789";
    return csi_link_crc32(0, check, 9) == 0xCBF43926u;
}

static int log_vprintf(const char *fmt, va_list args)
{
    char line[LOG_LINE_MAX];
    int n = vsnprintf(line, sizeof(line), fmt, args);
    if (n <= 0) {
        return n;
    }
    size_t len = (size_t)n < sizeof(line) ? (size_t)n : sizeof(line) - 1;
    /* Logs are best effort: never stall the caller waiting for the host. */
    csi_link_send(CSI_FRAME_LOG, line, len, 0);
    return n;
}

esp_err_t csi_link_init(void)
{
    s_lock = xSemaphoreCreateMutex();
    if (!s_lock) {
        return ESP_ERR_NO_MEM;
    }
    usb_serial_jtag_driver_config_t cfg = {
        .tx_buffer_size = LINK_TX_BUFFER,
        .rx_buffer_size = LINK_RX_BUFFER,
    };
    esp_err_t err = usb_serial_jtag_driver_install(&cfg);
    if (err != ESP_OK) {
        return err;
    }
    /* Console (printf/panic text) also goes through the driver from now on. */
    usb_serial_jtag_vfs_use_driver();
    esp_log_set_vprintf(log_vprintf);
    return ESP_OK;
}

esp_err_t csi_link_send(csi_frame_type_t type, const void *payload, size_t len, uint32_t timeout_ms)
{
    if (len > CSI_LINK_MAX_PAYLOAD) {
        return ESP_ERR_INVALID_SIZE;
    }
    if (!s_lock || xSemaphoreTake(s_lock, pdMS_TO_TICKS(timeout_ms)) != pdTRUE) {
        s_drops++;
        return ESP_ERR_TIMEOUT;
    }
    uint8_t *p = s_frame;
    *p++ = 0xA5;
    *p++ = 0x5A;
    uint8_t *body = p;
    p = csi_put_u8(p, CSI_LINK_PROTO_VERSION);
    p = csi_put_u8(p, (uint8_t)type);
    p = csi_put_u16(p, (uint16_t)len);
    memcpy(p, payload, len);
    p += len;
    p = csi_put_u32(p, csi_link_crc32(0, body, (size_t)(p - body)));
    size_t total = (size_t)(p - s_frame);

    esp_err_t ret = ESP_OK;
    /* The driver's ring buffer accepts the whole frame or nothing (returns 0 or `total`),
     * so a frame is either sent intact or counted as a drop. */
    int written = usb_serial_jtag_write_bytes(s_frame, total, pdMS_TO_TICKS(timeout_ms));
    if (written != (int)total) {
        s_drops++;
        ret = ESP_ERR_TIMEOUT;
    } else {
        s_sent++;
    }
    xSemaphoreGive(s_lock);
    return ret;
}

uint32_t csi_link_drops(void)
{
    return s_drops;
}

uint32_t csi_link_frames_sent(void)
{
    return s_sent;
}
