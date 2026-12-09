/*
 * CSI transmitter: ESP-NOW broadcast at a fixed rate on a fixed channel.
 *
 * Payload (16 B): magic "CST1", tx_seq, TX esp_timer time. The RX uses tx_seq to measure
 * loss on air. Status/HELLO frames go out over USB as well, so the TX can be checked on a
 * PC before it is moved to its place and powered from a charger.
 */
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#include "csi_link.h"
#include "csi_radio.h"
#include "driver/gpio.h"
#include "esp_app_desc.h"
#include "esp_chip_info.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_now.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"

static const char *TAG = "csi_tx";

static TaskHandle_t s_tx_task;
static volatile uint32_t s_send_ok;
static volatile uint32_t s_send_fail;
static volatile uint32_t s_send_err;

static void tick_cb(void *arg)
{
    /* esp_timer task context (not ISR): just wake the sender task. */
    xTaskNotifyGive(s_tx_task);
}

static void send_cb(const esp_now_send_info_t *info, esp_now_send_status_t status)
{
    if (status == ESP_NOW_SEND_SUCCESS) {
        s_send_ok++;
    } else {
        s_send_fail++;
    }
}

static void send_hello(void)
{
    uint8_t mac[6];
    csi_radio_own_mac(mac);
    esp_chip_info_t chip;
    esp_chip_info(&chip);
    char json[384];
    int n = snprintf(json, sizeof(json),
                     "{\"role\":\"tx\",\"proto\":%d,\"fw\":\"%s\",\"idf\":\"%s\","
                     "\"mac\":\"" MACSTR "\",\"band\":\"%s\",\"ch\":%d,\"bw\":%d,"
                     "\"rate_hz\":%d,\"tx_power_qdbm\":%d,\"country\":\"%s\","
                     "\"chip_rev\":%d,\"crc_selftest\":%s,\"uptime_us\":%" PRId64 "}",
                     CSI_LINK_PROTO_VERSION, esp_app_get_description()->version,
                     esp_get_idf_version(), MAC2STR(mac), csi_radio_band_name(),
                     csi_radio_channel(), csi_radio_bandwidth_mhz(), CONFIG_CSI_TX_RATE_HZ,
                     CONFIG_CSI_RADIO_TX_POWER_QDBM, CONFIG_CSI_RADIO_COUNTRY, chip.revision,
                     csi_link_crc_selftest() ? "true" : "false", esp_timer_get_time());
    if (n > 0) {
        csi_link_send(CSI_FRAME_HELLO, json, (size_t)n < sizeof(json) ? (size_t)n : sizeof(json) - 1, 10);
    }
}

static void send_status(uint32_t frames)
{
    uint8_t buf[44];
    uint8_t *p = buf;
    p = csi_put_u64(p, (uint64_t)esp_timer_get_time());
    p = csi_put_u32(p, 0);              /* csi_cb_total: n/a on TX */
    p = csi_put_u32(p, 0);              /* csi_cb_matched */
    p = csi_put_u32(p, 0);              /* queue_drops */
    p = csi_put_u32(p, csi_link_drops());
    p = csi_put_u32(p, frames);         /* frames_sent: ESP-NOW packets queued */
    p = csi_put_u32(p, s_send_ok);
    p = csi_put_u32(p, s_send_fail + s_send_err);
    p = csi_put_u32(p, esp_get_free_heap_size());
    p = csi_put_u8(p, 0);               /* role TX */
    p = csi_put_u8(p, csi_radio_channel());
    p = csi_put_u8(p, 0);
    p = csi_put_u8(p, 0);
    csi_link_send(CSI_FRAME_STATUS, buf, sizeof(buf), 10);
}

static void tx_task(void *arg)
{
    uint8_t payload[CSI_ESPNOW_PAYLOAD_LEN];
    uint32_t seq = 0;
    int64_t last_status = 0, last_hello = 0;
    bool led = false;
    for (;;) {
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
        int64_t now = esp_timer_get_time();
        uint8_t *p = payload;
        p = csi_put_u32(p, CSI_ESPNOW_MAGIC);
        p = csi_put_u32(p, seq);
        csi_put_u64(p, (uint64_t)now);
        esp_err_t err = esp_now_send(CSI_BROADCAST_MAC, payload, sizeof(payload));
        if (err != ESP_OK) {
            s_send_err++;
        }
        seq++;

        if (seq % (CONFIG_CSI_TX_RATE_HZ / 2) == 0) {
            led = !led; /* 1 Hz heartbeat while sending */
            gpio_set_level(CONFIG_CSI_TX_LED_GPIO, led);
        }
        if (now - last_status >= 1000000) {
            last_status = now;
            send_status(seq);
        }
        if (now - last_hello >= 10000000) {
            last_hello = now;
            send_hello();
        }
    }
}

void app_main(void)
{
    ESP_ERROR_CHECK(csi_link_init());
    gpio_reset_pin(CONFIG_CSI_TX_LED_GPIO);
    gpio_set_direction(CONFIG_CSI_TX_LED_GPIO, GPIO_MODE_OUTPUT);

    ESP_ERROR_CHECK(csi_radio_init(true));
    ESP_ERROR_CHECK(csi_radio_espnow_init());
    ESP_ERROR_CHECK(esp_now_register_send_cb(send_cb));

    ESP_LOGI(TAG, "crc selftest %s", csi_link_crc_selftest() ? "ok" : "FAILED");
    ESP_LOGI(TAG, "sending %d pkt/s from " MACSTR, CONFIG_CSI_TX_RATE_HZ, MAC2STR(csi_radio_tx_mac()));
    send_hello();

    xTaskCreate(tx_task, "csi_tx", 4096, NULL, 10, &s_tx_task);
    const esp_timer_create_args_t targs = {
        .callback = tick_cb,
        .name = "csi_tick",
    };
    esp_timer_handle_t timer;
    ESP_ERROR_CHECK(esp_timer_create(&targs, &timer));
    ESP_ERROR_CHECK(esp_timer_start_periodic(timer, 1000000 / CONFIG_CSI_TX_RATE_HZ));
}
