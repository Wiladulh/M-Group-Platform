#pragma once
// Vending pin map: ESP32-S3 DevKitC-1 N16R8 (16 MB flash, 8 MB octal PSRAM). Spec 9.1 and 9.2.
// This is the only file that may contain Vending pin numbers.
// GPIO33-37 (PSRAM), GPIO19 and GPIO20 (USB) must not be used.

// TFT ILI9341 2.8" 320x240, SPI
#define PIN_TFT_SCK 12
#define PIN_TFT_MOSI 11
#define PIN_TFT_MISO 13
#define PIN_TFT_CS 10
#define PIN_TFT_DC 9
#define PIN_TFT_RST 8
#define PIN_TFT_BL 14

// RFID RC522, second SPI bus
#define PIN_RC522_SCK 18
#define PIN_RC522_MOSI 17
#define PIN_RC522_MISO 16
#define PIN_RC522_SS 15
#define PIN_RC522_RST 7

// Keypad 4x4. Rows are outputs. Columns are inputs with internal pull-up.
#define PIN_KEYPAD_ROW1 1
#define PIN_KEYPAD_ROW2 2
#define PIN_KEYPAD_ROW3 3
#define PIN_KEYPAD_ROW4 4
#define PIN_KEYPAD_COL1 5
#define PIN_KEYPAD_COL2 6
#define PIN_KEYPAD_COL3 38
#define PIN_KEYPAD_COL4 39

// SG90 positional servos, one per slot (SLOT_COUNT = 5)
#define SLOT_COUNT 5
#define PIN_SERVO_SLOT1 40
#define PIN_SERVO_SLOT2 41
#define PIN_SERVO_SLOT3 42
#define PIN_SERVO_SLOT4 21
#define PIN_SERVO_SLOT5 47

// Green server status LED (anode via 330 ohm)
#define PIN_STATUS_LED 46
