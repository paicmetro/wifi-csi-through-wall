/*
 * csi_radio: Wi-Fi + ESP-NOW bring-up shared by the TX and RX firmware.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"
#include "esp_now.h"

#ifdef __cplusplus
extern "C" {
#endif

/* ESP-NOW payload sent by the TX (docs/protocol.md). */
#define CSI_ESPNOW_MAGIC 0x43535431u /* "CST1" */
#define CSI_ESPNOW_PAYLOAD_LEN 16

/* Start Wi-Fi in STA mode (not associated) on the configured channel/bandwidth.
 * The TX additionally takes the fixed TX MAC. */
esp_err_t csi_radio_init(bool is_tx);

/* Initialise ESP-NOW and add the broadcast peer with a fixed PHY rate (MCS0, long GI). */
esp_err_t csi_radio_espnow_init(void);

/* The configured TX MAC (CONFIG_CSI_RADIO_TX_MAC). */
const uint8_t *csi_radio_tx_mac(void);

/* Own station MAC (factory MAC for RX). */
void csi_radio_own_mac(uint8_t mac[6]);

uint8_t csi_radio_channel(void);
uint8_t csi_radio_bandwidth_mhz(void);
const char *csi_radio_band_name(void);

extern const uint8_t CSI_BROADCAST_MAC[6];

#ifdef __cplusplus
}
#endif
