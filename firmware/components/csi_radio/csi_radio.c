/*
 * csi_radio: Wi-Fi + ESP-NOW bring-up shared by the TX and RX firmware.
 *
 * Based on espressif/esp-csi examples/get-started (csi_send, csi_recv), adapted to
 * ESP-IDF v6.1 and to a fixed HT20 link by default.
 */
#include <stdio.h>
#include <string.h>

#include "csi_radio.h"
#include "esp_check.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_netif.h"
#include "esp_wifi.h"
#include "nvs_flash.h"
#include "sdkconfig.h"

static const char *TAG = "csi_radio";

const uint8_t CSI_BROADCAST_MAC[6] = {0xff, 0xff, 0xff, 0xff, 0xff, 0xff};
static uint8_t s_tx_mac[6];

/* ESP-IDF v6 renamed WIFI_BW_HT20/HT40 to WIFI_BW20/WIFI_BW40. */
#if CONFIG_CSI_RADIO_BW_HT40
#define RADIO_BW          WIFI_BW40
#define RADIO_SECOND      WIFI_SECOND_CHAN_BELOW
#define RADIO_PHYMODE     WIFI_PHY_MODE_HT40
#define RADIO_BW_MHZ      40
#else
#define RADIO_BW          WIFI_BW20
#define RADIO_SECOND      WIFI_SECOND_CHAN_NONE
#define RADIO_PHYMODE     WIFI_PHY_MODE_HT20
#define RADIO_BW_MHZ      20
#endif

#if CONFIG_CSI_RADIO_BAND_5G
#define RADIO_BAND_MODE   WIFI_BAND_MODE_5G_ONLY
#define RADIO_BAND_NAME   "5g"
#else
#define RADIO_BAND_MODE   WIFI_BAND_MODE_2G_ONLY
#define RADIO_BAND_NAME   "2g"
#endif

static esp_err_t parse_mac(const char *s, uint8_t out[6])
{
    unsigned int b[6];
    if (sscanf(s, "%x:%x:%x:%x:%x:%x", &b[0], &b[1], &b[2], &b[3], &b[4], &b[5]) != 6) {
        return ESP_ERR_INVALID_ARG;
    }
    for (int i = 0; i < 6; i++) {
        out[i] = (uint8_t)b[i];
    }
    return ESP_OK;
}

esp_err_t csi_radio_init(bool is_tx)
{
    ESP_RETURN_ON_ERROR(parse_mac(CONFIG_CSI_RADIO_TX_MAC, s_tx_mac), TAG, "bad CONFIG_CSI_RADIO_TX_MAC");

    esp_err_t ret = nvs_flash_init();
    if (ret == ESP_ERR_NVS_NO_FREE_PAGES || ret == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        ret = nvs_flash_init();
    }
    ESP_RETURN_ON_ERROR(ret, TAG, "nvs");

    ESP_RETURN_ON_ERROR(esp_event_loop_create_default(), TAG, "event loop");
    ESP_RETURN_ON_ERROR(esp_netif_init(), TAG, "netif");
    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_RETURN_ON_ERROR(esp_wifi_init(&cfg), TAG, "wifi init");
    ESP_RETURN_ON_ERROR(esp_wifi_set_mode(WIFI_MODE_STA), TAG, "mode");
    ESP_RETURN_ON_ERROR(esp_wifi_set_storage(WIFI_STORAGE_RAM), TAG, "storage");
    if (is_tx) {
        /* MAC must be set while the interface is stopped. */
        ESP_RETURN_ON_ERROR(esp_wifi_set_mac(WIFI_IF_STA, s_tx_mac), TAG, "set mac");
    }
    ESP_RETURN_ON_ERROR(esp_wifi_set_country_code(CONFIG_CSI_RADIO_COUNTRY, false), TAG, "country");
    ESP_RETURN_ON_ERROR(esp_wifi_start(), TAG, "start");

    ESP_RETURN_ON_ERROR(esp_wifi_set_band_mode(RADIO_BAND_MODE), TAG, "band mode");
    wifi_protocols_t protocols = {
        .ghz_2g = WIFI_PROTOCOL_11N,
        .ghz_5g = WIFI_PROTOCOL_11N,
    };
    ESP_RETURN_ON_ERROR(esp_wifi_set_protocols(WIFI_IF_STA, &protocols), TAG, "protocols");
    wifi_bandwidths_t bw = {
        .ghz_2g = RADIO_BW,
        .ghz_5g = RADIO_BW,
    };
    ESP_RETURN_ON_ERROR(esp_wifi_set_bandwidths(WIFI_IF_STA, &bw), TAG, "bandwidths");
    /* Power save would make the RX miss packets and the TX send in bursts. */
    ESP_RETURN_ON_ERROR(esp_wifi_set_ps(WIFI_PS_NONE), TAG, "ps");
    ESP_RETURN_ON_ERROR(esp_wifi_set_channel(CONFIG_CSI_RADIO_CHANNEL, RADIO_SECOND), TAG, "channel");
    ESP_RETURN_ON_ERROR(esp_wifi_set_max_tx_power(CONFIG_CSI_RADIO_TX_POWER_QDBM), TAG, "tx power");

    int8_t pwr = 0;
    esp_wifi_get_max_tx_power(&pwr);
    ESP_LOGI(TAG, "%s band %s ch %d bw %d MHz, max tx power %.2f dBm, country %s",
             is_tx ? "TX" : "RX", RADIO_BAND_NAME, CONFIG_CSI_RADIO_CHANNEL, RADIO_BW_MHZ,
             pwr * 0.25f, CONFIG_CSI_RADIO_COUNTRY);
    return ESP_OK;
}

esp_err_t csi_radio_espnow_init(void)
{
    ESP_RETURN_ON_ERROR(esp_now_init(), TAG, "esp_now_init");
    esp_now_peer_info_t peer = {
        .channel = CONFIG_CSI_RADIO_CHANNEL,
        .ifidx = WIFI_IF_STA,
        .encrypt = false,
    };
    memcpy(peer.peer_addr, CSI_BROADCAST_MAC, 6);
    ESP_RETURN_ON_ERROR(esp_now_add_peer(&peer), TAG, "add peer");
    /* Fixed, most robust rate: every packet uses the same modulation, so CSI is comparable
     * packet to packet and the link survives the wall loss. */
    esp_now_rate_config_t rate = {
        .phymode = RADIO_PHYMODE,
        .rate = WIFI_PHY_RATE_MCS0_LGI,
        .ersu = false,
        .dcm = false,
    };
    ESP_RETURN_ON_ERROR(esp_now_set_peer_rate_config(peer.peer_addr, &rate), TAG, "rate config");
    return ESP_OK;
}

const uint8_t *csi_radio_tx_mac(void)
{
    return s_tx_mac;
}

void csi_radio_own_mac(uint8_t mac[6])
{
    esp_wifi_get_mac(WIFI_IF_STA, mac);
}

uint8_t csi_radio_channel(void)
{
    return CONFIG_CSI_RADIO_CHANNEL;
}

uint8_t csi_radio_bandwidth_mhz(void)
{
    return RADIO_BW_MHZ;
}

const char *csi_radio_band_name(void)
{
    return RADIO_BAND_NAME;
}
