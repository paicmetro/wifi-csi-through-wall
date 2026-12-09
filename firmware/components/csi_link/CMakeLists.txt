idf_component_register(
    SRCS "csi_link.c"
    INCLUDE_DIRS "include"
    REQUIRES esp_driver_usb_serial_jtag log freertos
)
