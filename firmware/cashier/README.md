# M-Group Cashier Firmware

Direktori ini adalah implementasi baru yang terisolasi. Direktori `firmware-cashier/` dan seluruh kode lama di repositori `Wiladulh/M-Group` tidak diubah.

## Yang diadopsi

- Alur input keypad 4x4 dan pemetaan tombol dari Cashier lama, diselaraskan dengan GPIO final pada `firmware-cashier/include/pins_cashier.h`.
- Pembacaan UID RC522 memakai library MFRC522.
- Struktur layar OLED SSD1306 sesuai spesifikasi M-Group-Platform.
- Identitas transaksi dan retry menggunakan `CashierPay` yang sudah ada di `firmware-cashier/core/`.
- Cache, antrean, dan kebijakan offline menggunakan sumber `firmware-common/` secara langsung melalui translation-unit wrapper, bukan salinan implementasi.

## Kontrak API

Firmware ini hanya menggunakan API v1 yang telah tersedia di server:

- `POST /api/v1/payments`
- `POST /api/v1/balance-check`
- `GET /api/v1/transactions/{txn_uuid}`

Semua REST request memakai `Authorization: Bearer <device_token>` dan `X-Device-Id`. Body pembayaran menggunakan `txn_uuid`, `uid`, `amount`, `ts`, dan `pin`. Tidak ada endpoint baru yang dibuat.

Device ID dan Device Token harus dibuat melalui Admin WebUI dan dimasukkan pada portal setup perangkat. HTTPS ditolak jika Root CA belum dikonfigurasi; tidak ada mode TLS insecure.

## Build

Dari root repositori:

```bash
pio run -d firmware/cashier
```

Upload:

```bash
pio run -d firmware/cashier -t upload
```

## Batas implementasi saat ini

- Build target ini belum diverifikasi oleh CI atau perangkat fisik.
- Portal setup Wi-Fi memakai WiFiManager. Device ID dan Device Token tetap harus berasal dari server.
- Alur online pembayaran dan cek saldo tersedia dalam kode.
- Top-up operator, WebSocket binding/event, sinkronisasi offline persisten LittleFS, cache terenkripsi + PBKDF2 verifier, dan pemulihan antrean belum diimplementasikan. Mode offline sengaja dinonaktifkan agar tidak menerima pembayaran tanpa cache/verifier yang tervalidasi.
- Konfigurasi server HTTP hanya layak pada LAN tertutup; HTTPS memerlukan CA server yang benar.
- Tombol D membatalkan layar aktif; menu top-up belum diaktifkan.

Hardware pin map di `include/pins_cashier.h` mengikuti spesifikasi Cashier saat ini. GPIO0 dan GPIO4 adalah pin strap/boot-sensitive sesuai catatan wiring; jangan menekan tombol keypad saat reset/boot.
