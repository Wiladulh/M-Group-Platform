# Hardware

Sumber: spec §6 (Cashier) dan §9 (Vending). Semua pin Cashier berada di `include/pins_cashier.h` dan Vending di `include/pins_vending.h`. Tidak boleh ada nomor pin di luar file tersebut.

## Cashier: ESP32-WROOM-32 (D1 mini, flash 4 MB)

| Fungsi | Pin |
|---|---|
| OLED SSD1306 128x64 I2C (alamat 0x3C) | SDA = GPIO21, SCL = GPIO22 |
| RFID RC522 (SPI VSPI) | SS = GPIO5, SCK = GPIO18, MOSI = GPIO23, MISO = GPIO19, RST = GPIO27 |
| Keypad 4x4 baris (output) | GPIO32, GPIO25, GPIO4, GPIO0 |
| Keypad 4x4 kolom (input, pull-up internal) | GPIO26, GPIO33, GPIO17, GPIO16 |
| LED status server hijau (anoda lewat 330 Ω) | GPIO13 |
| Buzzer aktif (opsional) | GPIO14 |

**Perubahan kabel wajib dari wiring lama:** kolom 3 dipindah dari GPIO34 ke **GPIO17**, dan kolom 4 dari GPIO5 ke **GPIO16**. Ini menghindari bentrok dengan SS RC522. Kabel lain tidak berubah.

Catatan:
- GPIO34 tidak dipakai. Pin input-only dan tidak punya pull-up internal.
- GPIO0 (baris keypad) dan GPIO5 (SS) adalah strapping pin. Jangan menekan tombol keypad saat boot atau reset. Firmware menahan semua baris HIGH sejak awal `setup()`.
- GPIO12, GPIO15, dan GPIO2 dihindari kecuali terpaksa.
- Firmware memberi peringatan di serial jika sebuah kolom selalu LOW (tanda kabel atau short).
- 3V3 dan GND dipakai bersama untuk OLED, RC522, dan keypad.

## Vending: ESP32-S3 DevKitC-1 N16R8 (flash 16 MB, PSRAM 8 MB octal)

| Fungsi | Pin |
|---|---|
| TFT ILI9341 2.8" 320x240 SPI | SCK = 12, MOSI = 11, MISO = 13, CS = 10, DC = 9, RST = 8, BL = 14 |
| RFID RC522 (SPI kedua) | SCK = 18, MOSI = 17, MISO = 16, SS = 15, RST = 7 |
| Keypad 4x4 baris (output) | 1, 2, 3, 4 |
| Keypad 4x4 kolom (input, pull-up internal) | 5, 6, 38, 39 |
| Servo slot 1–5 (SG90 180°) | GPIO40, GPIO41, GPIO42, GPIO21, GPIO47 |
| LED status server hijau (anoda lewat 330 Ω) | GPIO46 |

Catatan:
- GPIO33–37 dipakai PSRAM dan GPIO19/20 dipakai USB. Jangan dipakai.
- GPIO3 adalah strapping pin. Jangan menekan keypad saat boot.
- Tidak ada buzzer. Sensor foto (photodiode) satu unit untuk semua slot bersifat opsional, diaktifkan per perangkat dengan `has_drop_sensor=true` (default `false`, diatur dari portal). Jika `false`, penyerahan dianggap berhasil setelah gerakan servo selesai. Jika `true`, `ok` hanya saat sensor mendeteksi produk dalam 3 detik setelah servo mulai bergerak. Pin GPIO sensor belum ditentukan.

## Catu daya servo (wajib)

- Servo harus diberi daya dari sumber 5 V terpisah dengan arus minimal 2 A. Jangan dari pin 5 V board atau USB.
- GND catu servo harus disambung ke GND ESP32.
- Pasang kapasitor 470–1000 µF pada rel 5 V servo.
- Sinyal 3,3 V dari ESP32 cukup untuk SG90.

## BOM

Daftar komponen di bawah diambil dari spec. Jumlah pasti dan harga belum ditetapkan dan perlu dilengkapi.

| Komponen | Jumlah | Catatan |
|---|---|---|
| ESP32-WROOM-32 D1 mini (Cashier) | 1 | 4 MB flash |
| ESP32-S3 DevKitC-1 N16R8 (Vending) | 1 per vending | 16 MB flash, 8 MB PSRAM |
| OLED SSD1306 128x64 I2C | 1 per Cashier | |
| RFID RC522 | 1 per perangkat | |
| Keypad matriks 4x4 | 1 per perangkat | |
| LED hijau 5 mm dan resistor 330 Ω | 1 per perangkat | |
| Buzzer aktif | 0–1 per Cashier | Opsional |
| TFT ILI9341 2.8" | 1 per Vending | |
| Servo SG90 180° | 5 per Vending | `SLOT_COUNT=5` |
| Catu daya 5 V minimal 2 A | 1 per Vending | Untuk servo |
| Kapasitor 470–1000 µF | 1 per Vending | Rel 5 V servo |
