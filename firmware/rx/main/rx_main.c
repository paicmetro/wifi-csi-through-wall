/*
 * CSI receiver: captures CSI of the TX's ESP-NOW broadcasts and streams it to the PC.
 *
 * The CSI callback runs in the Wi-Fi task, so it only copies the data into a queue;
 * a separate task encodes binary frames (docs/protocol.md) and writes them to USB.
 * Every loss point has a counter (air: tx_seq gaps, RX: queue_drops, USB: link_drops),
 * reported once per second in a STATUS frame.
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
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "sdkconfig.h"

#if __has_include("esp_csi_gain_ctrl.h")
#include "esp_csi_gain_ctrl.h"
#define HAVE_GAIN_CTRL 1
#else
#define HAVE_GAIN_CTRL 0
#endif

/* A disabled bool Kconfig option is not defined at all. */
#ifdef CONFIG_CSI_RX_FORCE_GAIN
#define FORCE_GAIN 1
#else
#define FORCE_GAIN 0
#endif

#if FORCE_GAIN && !HAVE_GAIN_CTRL
#error "CONFIG_CSI_RX_FORCE_GAIN needs the esp_csi_gain_ctrl component"
#endif

static const char *TAG = "csi_rx";

#define CSI_MAX_LEN      512   /* HE20 SU gives 490 B; HT20 gives 114 B */
#define RXCTRL_MAX_LEN   64
#define ESPNOW_BODY_OFS  15    /* ESP-NOW vendor-specific body offset in info->payload */
#define CSI_HDR_LEN      41

#define FLAG_GAIN_VALID  0x01
#define FLAG_TXSEQ_VALID 0x02
#define FLAG_CSI_VALID   0x04  /* rx_ctrl.rx_channel_estimate_info_vld */

typedef struct {
    int64_t local_us;
    uint32_t tx_seq;
    uint32_t rx_timestamp_us;
    int8_t rssi;
    int8_t noise_floor;
    uint8_t agc_gain;
    int8_t fft_gain;
    uint8_t channel;
    uint8_t secondary;
    uint8_t rate;
    uint8_t rx_format;
    uint16_t sig_len;
    uint8_t first_word_invalid;
    uint8_t flags;
    uint8_t mac[6];
    uint16_t csi_len;
    uint8_t rx_ctrl[RXCTRL_MAX_LEN];
    int8_t csi[CSI_MAX_LEN];
} csi_item_t;

_Static_assert(sizeof(wifi_pkt_rx_ctrl_t) <= RXCTRL_MAX_LEN, "rx_ctrl larger than reserved space");

static QueueHandle_t s_queue;
static volatile uint32_t s_cb_total, s_cb_matched, s_queue_drops, s_espnow_rx;
static volatile int8_t s_last_rssi;
static uint32_t s_rx_seq;
static uint8_t s_own_mac[6];

static void csi_cb(void *ctx, wifi_csi_info_t *info)
{
    s_cb_total++;
    if (!info || !info->buf || memcmp(info->mac, csi_radio_tx_mac(), 6) != 0) {
        return;
    }
    s_cb_matched++;

    static csi_item_t item; /* Wi-Fi task only; copied into the queue by value */
    const wifi_pkt_rx_ctrl_t *rx = &info->rx_ctrl;
    item.local_us = esp_timer_get_time();
    item.rx_timestamp_us = rx->timestamp;
    item.rssi = rx->rssi;
    item.noise_floor = rx->noise_floor;
    item.channel = rx->channel;
    item.secondary = rx->second;
    item.rate = rx->rate;
    item.rx_format = rx->cur_bb_format;
    item.sig_len = rx->sig_len;
    item.first_word_invalid = info->first_word_invalid;
    item.flags = rx->rx_channel_estimate_info_vld ? FLAG_CSI_VALID : 0;
    memcpy(item.mac, info->mac, 6);
    memcpy(item.rx_ctrl, rx, sizeof(*rx));

    uint8_t agc = 0;
    int8_t fft = 0;
#if HAVE_GAIN_CTRL
    esp_csi_gain_ctrl_get_rx_gain(rx, &agc, &fft);
    item.flags |= FLAG_GAIN_VALID;
#endif
    item.agc_gain = agc;
    item.fft_gain = fft;
#if FORCE_GAIN
    /* Optional: learn the gain over the first packets, then freeze AGC to it. */
    static uint32_t n_gain;
    if (n_gain < 100) {
        esp_csi_gain_ctrl_record_rx_gain(agc, fft);
    } else if (n_gain == 100) {
        uint8_t agc_b = 0;
        int8_t fft_b = 0;
        esp_csi_gain_ctrl_get_rx_gain_baseline(&agc_b, &fft_b);
        esp_csi_gain_ctrl_set_rx_force_gain(agc_b, fft_b);
    }
    n_gain++;
#endif

    item.tx_seq = 0;
    if (info->payload && info->payload_len >= ESPNOW_BODY_OFS + CSI_ESPNOW_PAYLOAD_LEN) {
        const uint8_t *b = info->payload + ESPNOW_BODY_OFS;
        uint32_t magic = b[0] | (b[1] << 8) | (b[2] << 16) | ((uint32_t)b[3] << 24);
        if (magic == CSI_ESPNOW_MAGIC) {
            item.tx_seq = b[4] | (b[5] << 8) | (b[6] << 16) | ((uint32_t)b[7] << 24);
            item.flags |= FLAG_TXSEQ_VALID;
        }
    }

    uint16_t n = info->len > CSI_MAX_LEN ? CSI_MAX_LEN : info->len;
    item.csi_len = n;
    memcpy(item.csi, info->buf, n);
    s_last_rssi = item.rssi;

    if (xQueueSend(s_queue, &item, 0) != pdTRUE) {
        s_queue_drops++;
    }
}

static void espnow_recv_cb(const esp_now_recv_info_t *info, const uint8_t *data, int len)
{
    if (info && memcmp(info->src_addr, csi_radio_tx_mac(), 6) == 0) {
        s_espnow_rx++;
    }
}

static size_t encode_csi(const csi_item_t *it, uint8_t *out)
{
    uint8_t *p = out;
    p = csi_put_u32(p, s_rx_seq++);
    p = csi_put_u32(p, it->tx_seq);
    p = csi_put_u64(p, (uint64_t)it->local_us);
    p = csi_put_u32(p, it->rx_timestamp_us);
    p = csi_put_u8(p, (uint8_t)it->rssi);
    p = csi_put_u8(p, (uint8_t)it->noise_floor);
    p = csi_put_u8(p, it->agc_gain);
    p = csi_put_u8(p, (uint8_t)it->fft_gain);
    p = csi_put_u8(p, it->channel);
    p = csi_put_u8(p, it->secondary);
    p = csi_put_u8(p, it->rate);
    p = csi_put_u8(p, it->rx_format);
    p = csi_put_u16(p, it->sig_len);
    p = csi_put_u8(p, it->first_word_invalid);
    p = csi_put_u8(p, it->flags);
    memcpy(p, it->mac, 6);
    p += 6;
    p = csi_put_u8(p, (uint8_t)sizeof(wifi_pkt_rx_ctrl_t));
    p = csi_put_u16(p, it->csi_len);
    memcpy(p, it->rx_ctrl, sizeof(wifi_pkt_rx_ctrl_t));
    p += sizeof(wifi_pkt_rx_ctrl_t);
    memcpy(p, it->csi, it->csi_len);
    p += it->csi_len;
    return (size_t)(p - out);
}

static void send_hello(void)
{
    esp_chip_info_t chip;
    esp_chip_info(&chip);
    const uint8_t *tx = csi_radio_tx_mac();
    char json[448];
    int n = snprintf(json, sizeof(json),
                     "{\"role\":\"rx\",\"proto\":%d,\"fw\":\"%s\",\"idf\":\"%s\","
                     "\"mac\":\"" MACSTR "\",\"tx_mac\":\"" MACSTR "\",\"band\":\"%s\","
                     "\"ch\":%d,\"bw\":%d,\"country\":\"%s\",\"gain_ctrl\":%s,\"force_gain\":%s,"
                     "\"rx_ctrl_len\":%d,\"chip_rev\":%d,\"crc_selftest\":%s,\"uptime_us\":%" PRId64 "}",
                     CSI_LINK_PROTO_VERSION, esp_app_get_description()->version,
                     esp_get_idf_version(), MAC2STR(s_own_mac), MAC2STR(tx),
                     csi_radio_band_name(), csi_radio_channel(), csi_radio_bandwidth_mhz(),
                     CONFIG_CSI_RADIO_COUNTRY, HAVE_GAIN_CTRL ? "true" : "false",
                     FORCE_GAIN ? "true" : "false",
                     (int)sizeof(wifi_pkt_rx_ctrl_t), chip.revision,
                     csi_link_crc_selftest() ? "true" : "false", esp_timer_get_time());
    if (n > 0) {
        csi_link_send(CSI_FRAME_HELLO, json, (size_t)n < sizeof(json) ? (size_t)n : sizeof(json) - 1, 10);
    }
}

static void send_status(void)
{
    uint8_t buf[44];
    uint8_t *p = buf;
    p = csi_put_u64(p, (uint64_t)esp_timer_get_time());
    p = csi_put_u32(p, s_cb_total);
    p = csi_put_u32(p, s_cb_matched);
    p = csi_put_u32(p, s_queue_drops);
    p = csi_put_u32(p, csi_link_drops());
    p = csi_put_u32(p, csi_link_frames_sent());
    p = csi_put_u32(p, s_espnow_rx);
    p = csi_put_u32(p, 0);
    p = csi_put_u32(p, esp_get_free_heap_size());
    p = csi_put_u8(p, 1); /* role RX */
    p = csi_put_u8(p, csi_radio_channel());
    p = csi_put_u8(p, (uint8_t)s_last_rssi);
    p = csi_put_u8(p, 0);
    csi_link_send(CSI_FRAME_STATUS, buf, sizeof(buf), 10);
}

static void writer_task(void *arg)
{
    static csi_item_t item;
    static uint8_t payload[CSI_HDR_LEN + RXCTRL_MAX_LEN + CSI_MAX_LEN];
    int64_t last_status = 0, last_hello = 0;
    uint32_t n = 0;
    bool led = false;
    for (;;) {
        if (xQueueReceive(s_queue, &item, pdMS_TO_TICKS(100)) == pdTRUE) {
            size_t len = encode_csi(&item, payload);
            csi_link_send(CSI_FRAME_CSI, payload, len, 5);
            if (++n % 50 == 0) {
                led = !led; /* blinks at 1 Hz while 100 pkt/s arrive: placement check */
                gpio_set_level(CONFIG_CSI_RX_LED_GPIO, led);
            }
        }
        int64_t now = esp_timer_get_time();
        if (now - last_status >= 1000000) {
            last_status = now;
            send_status();
        }
        if (now - last_hello >= 10000000) {
            last_hello = now;
            send_hello();
        }
    }
}

static void csi_init(void)
{
    ESP_ERROR_CHECK(esp_wifi_set_promiscuous(true));
    wifi_csi_config_t cfg = {
        .enable = true,
        .acquire_csi_legacy = false,
        .acquire_csi_force_lltf = false, /* HT-LTF: 57 subcarriers in HT20 */
        .acquire_csi_ht20 = true,
        .acquire_csi_ht40 = true,
        .acquire_csi_vht = false,
        .acquire_csi_su = true,          /* HE20 SU, for a later HE experiment */
        .acquire_csi_mu = false,
        .acquire_csi_dcm = false,
        .acquire_csi_beamformed = false,
        .acquire_csi_he_stbc_mode = 2,
        .val_scale_cfg = 0,
        .dump_ack_en = false,
        /* remaining fields (incl. lltf_bit_mode on IDF >= 6.1) stay 0 */
    };
    ESP_ERROR_CHECK(esp_wifi_set_csi_config(&cfg));
    ESP_ERROR_CHECK(esp_wifi_set_csi_rx_cb(csi_cb, NULL));
    ESP_ERROR_CHECK(esp_wifi_set_csi(true));
}

void app_main(void)
{
    ESP_ERROR_CHECK(csi_link_init());
    gpio_reset_pin(CONFIG_CSI_RX_LED_GPIO);
    gpio_set_direction(CONFIG_CSI_RX_LED_GPIO, GPIO_MODE_OUTPUT);

    s_queue = xQueueCreate(CONFIG_CSI_RX_QUEUE_LEN, sizeof(csi_item_t));
    if (!s_queue) {
        ESP_LOGE(TAG, "queue alloc failed");
        abort();
    }

    ESP_ERROR_CHECK(csi_radio_init(false));
    csi_radio_own_mac(s_own_mac);
    ESP_ERROR_CHECK(csi_radio_espnow_init());
    ESP_ERROR_CHECK(esp_now_register_recv_cb(espnow_recv_cb));
    xTaskCreate(writer_task, "csi_writer", 4096, NULL, 5, NULL);
    csi_init();

    ESP_LOGI(TAG, "crc selftest %s", csi_link_crc_selftest() ? "ok" : "FAILED");
    ESP_LOGI(TAG, "RX " MACSTR " listening for TX " MACSTR, MAC2STR(s_own_mac),
             MAC2STR(csi_radio_tx_mac()));
    send_hello();
}
