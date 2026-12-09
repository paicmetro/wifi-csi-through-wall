idf_component_register(
    SRCS "tx_main.c"
    INCLUDE_DIRS "."
    REQUIRES csi_link csi_radio esp_wifi esp_timer esp_driver_gpio esp_app_format
)
