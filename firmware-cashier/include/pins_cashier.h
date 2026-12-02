#pragma once
// Cashier pin map: ESP32-WROOM-32 (D1 mini, 4 MB flash). Spec 6.1 and 6.2.
// This is the only file that may contain Cashier pin numbers.

// OLED SSD1306 128x64, I2C, address 0x3C
#define PIN_OLED_SDA 21
#define PIN_OLED_SCL 22
#define OLED_I2C_ADDR 0x3C

// RFID RC522, SPI (VSPI)
#define PIN_RC522_SS 5
#define PIN_RC522_SCK 18
#define PIN_RC522_MOSI 23
#define PIN_RC522_MISO 19
#define PIN_RC522_RST 27

// Keypad 4x4. Rows are outputs. Columns are inputs with internal pull-up.
// Spec 6.2: columns 3 and 4 moved from GPIO34 and GPIO5 to GPIO17 and GPIO16.
#define PIN_KEYPAD_ROW1 32
#define PIN_KEYPAD_ROW2 25
#define PIN_KEYPAD_ROW3 4
#define PIN_KEYPAD_ROW4 0
#define PIN_KEYPAD_COL1 26
#define PIN_KEYPAD_COL2 33
#define PIN_KEYPAD_COL3 17
#define PIN_KEYPAD_COL4 16

// Green server status LED (anode via 330 ohm)
#define PIN_STATUS_LED 13

// Active buzzer (optional, firmware must run without it)
#define PIN_BUZZER 14
