# stm32-radar-hub (stage E2)

STM32 Nucleo-L476RG reading two 24 GHz radars and forwarding timestamped frames to the PC over
the ST-Link virtual COM port:

- HLK-LD2450: x/y position of up to three moving targets
- HLK-LD2410C: presence, including a person who is not moving

Both radars on separate UARTs with DMA reception. UART frame formats, baud rates and pin
assignments will be taken from the HLK datasheets and the Nucleo-L476RG user manual (UM1724)
before any code is written. Not started yet: the radars arrive 2–3 weeks after the ESP32 boards.
