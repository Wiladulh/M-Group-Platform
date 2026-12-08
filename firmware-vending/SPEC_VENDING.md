# SPEC_VENDING: Spesifikasi Firmware Vending (ESP32-S3 DevKitC-1 N16R8)

Dokumen ini adalah panduan kerja untuk menulis firmware Vending. Sumber kebenaran tetap
`m-group-platform-spec.md` (v1.4). Dokumen ini merangkum bagian yang dibutuhkan firmware, memberi
daftar API yang harus dipanggil beserta bentuk request dan response dari kode server yang sudah
dibangun, dan menunjukkan modul yang wajib ada.

Jika dokumen ini bertentangan dengan spec, spec yang berlaku. Jika bertentangan dengan kode server,
kode server yang berlaku, lalu catat selisihnya di bagian 14.

---

## 1. Cakupan

Firmware Vending adalah mesin penjual otomatis 5 slot:

- Pembeli memilih slot di layar, menempelkan kartu, memasukkan PIN 4 digit, lalu mesin
  mengeluarkan satu produk (satu servo, satu siklus).
- Satu transaksi hanya untuk satu produk (spec 9.2, keputusan 34).
- Cek saldo tersedia dan hanya online (spec 8).
- Top-up, binding, dan reset PIN tidak ada di Vending (spec 6.6 dan 7).
- Bayar boleh offline (spec 10), dengan aturan yang sama dengan Cashier.

## 2. Sumber dan tautan

| Topik | Sumber |
|---|---|
| Pin ESP32-S3 | `firmware-vending/include/pins_vending.h` (satu-satunya file yang boleh berisi nomor GPIO) |
| Hardware, servo, partisi | spec 9.1 sampai 9.3 |
| Katalog dan gambar | spec 9.4, 14.11 |
| Alur beli dan dispense | spec 9.5 |
| Layar dan keamanan cache | spec 9.6 |
| Provisioning | spec 9.7, 6.8 |
| Offline | spec 10 |
| LED dan reconnect | spec 11 |
| Protokol WebSocket | spec 13 |
| Kode server | `server/app/routers/vending.py`, `device.py`, `sync.py`, `media.py`, `server/app/services/vending.py`, `vending_stock.py`, `server/app/schemas/vending.py`, `sync.py`, `server/app/ws/*` |
| Logika offline bersama | `firmware-common/` (lihat bagian 10) |

## 3. Hardware (ringkasan spec 9.1 dan `pins_vending.h`)

| Komponen | Pin | Catatan |
|---|---|---|
| TFT ILI9341 2.8" 320x240 (SPI) | SCK=12, MOSI=11, MISO=13, CS=10, DC=9, RST=8, BL=14 | |
| RFID RC522 (SPI kedua) | SCK=18, MOSI=17, MISO=16, SS=15, RST=7 | |
| Keypad baris (output) | 1, 2, 3, 4 | |
| Keypad kolom (input pull-up) | 5, 6, 38, 39 | |
| Servo slot 1 sampai 5 | 40, 41, 42, 21, 47 | `SLOT_COUNT = 5` |
| LED status hijau | 46 (anoda lewat 330 Ω) | |

Aturan keras:
- Dilarang memakai GPIO 33 sampai 37 (PSRAM octal) dan GPIO 19, 20 (USB).
- Tidak ada nomor GPIO di luar `pins_vending.h`.
- Tidak ada buzzer dan tidak ada sensor jatuh (spec 9.1).
- Jangan tekan keypad saat boot (GPIO3 strapping).
- Servo wajib memakai catu 5 V terpisah minimal 2 A, dengan GND yang sama dengan ESP32 dan kapasitor
  470 sampai 1000 µF di rel 5 V servo (spec 9.1). Jangan ambil 5 V dari pin board.

Tata letak keypad (spec 9.1): `A`=Beli, `B`=Cek Saldo, `D`=Batal, `#`=OK, `*`=hapus, angka = nomor slot atau PIN.

Pemindaian keypad tiap 10 ms, debounce 30 ms. RFID di-poll tiap 100 ms hanya saat menunggu kartu.
Timeout idle layar 60 detik kembali ke layar utama. Lampu latar redup setelah 120 detik (spec 9.6).

## 4. Konfigurasi dan partisi

### 4.1 Partisi flash (16 MB, spec 9.3)

| Partisi | Ukuran | Isi |
|---|---|---|
| nvs | 24 KB | Device Key, hash Setup Code, `boot_counter`, `seq`, kunci enkripsi cache, penghitung reboot |
| otadata | 8 KB | Disediakan sesuai spec, OTA tidak dipakai di v1.3 |
| app0 | 3 MB | Firmware |
| app1 | 3 MB | Disediakan sesuai spec |
| littlefs | ~9.5 MB | `/config.json`, `/catalog.json`, `/img/<product_id>_<hash8>.jpg`, `/cache/members.bin`, `/queue/pending.log`, `/queue/state.json` |

### 4.2 `config.json` (LittleFS)

```json
{
  "device_id": "VND-001",
  "server_url": "http://192.168.1.10:8000",
  "server_url_fallback": "http://mgroup.local:8000",
  "wifi": [{"ssid": "...", "pass": "..."}],
  "has_drop_sensor": false
}
```

`slot_count` tidak disimpan di perangkat. Nilainya diambil dari server (`GET /api/v1/device/config`), sesuai spec 9.7.

### 4.3 Yang masuk NVS

| Kunci | Isi |
|---|---|
| `device_token` | Device Key, Bearer token |
| `setup_hash`, `setup_salt` | PBKDF2 hash Setup Code |
| `boot_counter`, `seq` | Monotonic, untuk `txn_uuid` (spec 10.3) |
| `cache_key` | Kunci AES-256 untuk `members.bin`, dibuat sekali saat provisioning, tidak pernah ditampilkan (spec 9.6, 9.7) |
| `reboot_count_10m` | Batas restart 1x per 10 menit (spec 11.2) |
| `setup_fail` | Penghitung gagal Setup Code dan waktu kunci |
| `last_sync_ts` | Waktu sync sukses terakhir (rule 6 spec 10.2) |

## 5. Mesin status layar

| State | Masuk | Keluar |
|---|---|---|
| `BOOT` | Power on | `UNCONFIGURED` atau `MAIN` |
| `UNCONFIGURED` | Belum ada `config.json` atau Device Key | `PORTAL` |
| `PORTAL` | Setup Code benar, atau tahan `D`+`*` 5 detik | `MAIN` setelah Save and Reboot |
| `MAIN` | Grid 5 produk (gambar, nama, harga, nomor slot, `HABIS`, atau `TIDAK TERSEDIA`) | `SLOT_SELECT` atau `BAL_CARD` atau `STATUS` |
| `SLOT_SELECT` | `A` lalu angka slot, lalu `#` | `CONFIRM` atau `MAIN` (`D`, atau timeout) |
| `CONFIRM` | Slot dipilih, tampil produk dan harga | `CARD` setelah `#` |
| `CARD` | Tunggu kartu (30 dtk) | `PIN` (kartu terbaca) atau `MAIN` |
| `PIN` | Masukkan PIN 4 digit | `PAY_SEND` setelah `#` |
| `PAY_SEND` | POST `/vending/payments` atau jalur offline | `DISPENSING` atau `RESULT` |
| `DISPENSING` | Servo bergerak (satu siklus) | `REPORT` |
| `REPORT` | POST `/vending/payments/{txn_uuid}/dispense-result` | `RESULT` |
| `RESULT` | Sukses, gagal (refund), atau status tidak pasti | `MAIN` (tombol apa pun, atau timeout 60 dtk) |
| `BAL_CARD` / `BAL_PIN` / `BAL_RESULT` | `B` di MAIN | `MAIN` (sama dengan Cashier, bagian 8) |
| `STATUS` | Layar status (WiFi, WS, antrean) | `MAIN` |
| `SETUP_CODE` | Tahan `D`+`*` 5 detik di MAIN | `PORTAL` (benar) atau `MAIN` |
| `DEGRADED` | Gagal kritis (LittleFS penuh, servo error) | Ditampilkan sebagai pesan, tidak mengunci mesin |

Aturan:
- Saat `PAY_SEND`, `DISPENSING`, dan `REPORT` aktif, perangkat tidak boleh menerima transaksi baru. Status
  `busy` dikirim lewat WS (spec 6.4 berlaku juga untuk Vending).
- Saat `PORTAL` aktif, transaksi dinonaktifkan (spec 6.8).
- LED tidak boleh diblokir oleh state apa pun (spec 11.1).

## 6. Katalog dan gambar (spec 9.4)

### 6.1 `GET /api/v1/vending/catalog?since=<version>`

- Kirim `since` dengan versi katalog yang sudah ada (kosong saat pertama kali).
- Server membalas `304` jika versi sama. Perangkat tidak mengubah apa pun.
- Server membalas `200` dengan body di bawah. Setiap slot dari 1 sampai `slot_count` selalu muncul,
  termasuk slot kosong (`product_id` null).

Contoh response:

```json
{
  "version": 7,
  "slot_count": 5,
  "slots": [
    {
      "slot_no": 1,
      "product_id": 3,
      "name": "Air Mineral 600ml",
      "price": 4000,
      "stock": 12,
      "is_active": true,
      "image_hash": "1a2b3c4d",
      "image_sha256": "f0e1...64 karakter hex",
      "image_size": 18342,
      "image_url": "<MEDIA_URL_PREFIX>/3_1a2b3c4d.jpg",
      "servo_type": "positional",
      "home_deg": 0,
      "dispense_deg": 90,
      "hold_ms": 700,
      "run_ms": 0
    },
    {
      "slot_no": 2,
      "product_id": null,
      "name": null,
      "price": null,
      "stock": 0,
      "is_active": false,
      "image_hash": null,
      "image_sha256": null,
      "image_size": null,
      "image_url": null,
      "servo_type": "positional",
      "home_deg": 0,
      "dispense_deg": 90,
      "hold_ms": 700,
      "run_ms": 0
    }
  ]
}
```

Catatan `is_active` (lihat bagian 14 nomor 3): nilainya `true` hanya jika produk aktif dan
`stock - reserved_stock > 0`. Jadi `false` bisa berarti tidak tersedia atau habis.

### 6.2 Pemetaan layar `HABIS` dan `TIDAK TERSEDIA`

Spec 9.5 membedakan dua label, tetapi katalog hanya memberi satu bendera `is_active`. Usulan pemetaan:

| Kondisi | Label di layar |
|---|---|
| `product_id` null, atau `name` null | `KOSONG` (tidak ada produk) |
| `stock == 0` | `HABIS` |
| `stock > 0` dan `is_active == false` dan produk dinonaktifkan | `TIDAK TERSEDIA` |
| `stock > 0` dan `is_active == false` karena stok ditahan transaksi | `HABIS` |

Pemisahan produk dinonaktifkan dan stok ditahan belum bisa dibedakan dari katalog. Lihat bagian 14 nomor 3.

### 6.3 Gambar produk (spec 9.4, 14.11)

- Gambar 160x160 JPEG, kualitas 80, maksimal 20 KB. Nama file mengandung 8 karakter hash.
- Unduh hanya gambar yang hash-nya belum ada di LittleFS. Hapus gambar yatim (tidak ada di katalog).
- Unduh ke `.part`, verifikasi ukuran dan SHA-256 penuh, lalu rename atomik.
- Gagal: hapus `.part`, gambar lama tidak disentuh. Coba lagi dengan backoff 5 detik sampai 5 menit.
- Sebelum unduh, cek sisa LittleFS: harus lebih besar dari `size + 64 KB`. Jika tidak cukup, hapus gambar yatim
  dan cek lagi. Jika tetap tidak cukup, laporkan `LITTLEFS_FULL` di heartbeat.
- Gambar yang gagal verifikasi tidak merusak gambar lama.

Unduhan: `GET /api/v1/media/products/<file_name>` dengan header Bearer dan `X-Device-Id`. Server mengirim
`image/jpeg` dengan `Cache-Control: public, max-age=31536000, immutable`. Nama file tidak pernah berubah
karena mengandung hash.

### 6.4 Jadwal katalog

- Sinkronkan katalog tiap 60 detik saat online (spec 9.4).
- Sinkronkan segera saat WS `catalog.changed` masuk.
- Tulis `/catalog.json` atomik: tulis ke `.tmp`, lalu rename.

## 7. Alur beli online (spec 9.5)

1. Tampilkan grid katalog di `MAIN`.
2. `A`, angka slot, `#`. Tampilkan konfirmasi produk dan harga.
3. `#` lagi. Tunggu kartu 30 detik.
4. Kartu terbaca. Tampil `Masukkan PIN`. Tiap digit tampil sebagai `*`.
5. `#`. Buat `txn_uuid` baru. Kirim `POST /api/v1/vending/payments`.
6. Server mendebit saldo secara atomik dan membuat transaksi `PENDING_DISPENSE`. Balasan berisi
   `txn_uuid`, `product_name`, `amount`, `balance_after`.
7. Simpan `txn_uuid` dan slot ke `/queue/state.json` (fsync) SEBELUM servo bergerak.
8. Gerakkan servo satu siklus (bagian 8).
9. Hasil servo:
   - Berhasil: kirim `POST /api/v1/vending/payments/{txn_uuid}/dispense-result` dengan `{"result": "ok"}`.
     Server mengubah status menjadi `COMPLETED` dan mengurangi stok.
   - Gagal: kirim `{"result": "failed"}`. Server membuat refund otomatis dan status menjadi `DISPENSE_FAILED`.
10. Hapus `/queue/state.json` setelah balasan server diterima.
11. Tampilkan hasil ke pembeli. Jangan tampilkan "gagal" sebelum refund dikonfirmasi server atau sebelum
    jalur offline mengambil alih.

Catatan `dispense-result`: endpoint hanya menerima `ok` atau `failed` (`DispenseResultRequest`). Nilai
`unknown` ditolak dengan `VALIDATION_ERROR` (lihat bagian 14 nomor 1).

### 7.1 Pemulihan setelah reboot atau listrik mati

- Saat boot, jika `/queue/state.json` ada, transaksi itu berada di `PENDING_DISPENSE` dan hasil servo tidak diketahui.
- Perangkat tidak boleh mengulang servo.
- Keputusan belum ditetapkan (lihat bagian 14 nomor 1). Usulan default dari spec: biarkan server
  melakukan refund otomatis untuk `PENDING_DISPENSE` yang lebih tua dari 2 menit.

### 7.2 Pesan layar

Gunakan teks dari bagian 11 `SPEC_CASHIER.md` untuk error umum. Teks khusus Vending:

| Situasi | Teks |
|---|---|
| Produk habis | `HABIS` |
| Produk tidak aktif | `TIDAK TERSEDIA` |
| Slot kosong | `KOSONG` (usulan, bukan dari spec) |
| Sedang mengeluarkan produk | `Mengeluarkan produk...` |
| Produk gagal keluar | `Produk gagal keluar. Saldo dikembalikan.` |
| Status tidak pasti | `STATUS TIDAK PASTI, hubungi admin` + `txn_uuid` |

## 8. Dispenser (spec 9.2)

### 8.1 Interface

```cpp
class IDispenser {
 public:
  virtual ~IDispenser() = default;
  virtual bool dispense(uint8_t slotNo) = 0;   // true = siklus selesai tanpa error
};
```

Implementasi saat ini: `ServoDispenser`. Interface harus mengizinkan driver lain (shift register) di masa depan.

### 8.2 `ServoDispenser`

- PWM 50 Hz, lebar pulsa 500 sampai 2400 µs (ESP32Servo).
- `positional` (default): dari `home_deg` (default 0) ke `dispense_deg` (default 90) searah jarum jam,
  tahan `hold_ms` (default 700), lalu kembali ke `home_deg`. Satu siklus = satu produk.
- `continuous` (opsional, tidak default): pulsa 1700 µs selama `run_ms` (default 1000), lalu berhenti di 1500 µs.
- Hanya satu servo bergerak dalam satu waktu (mutex). Jika mutex tidak didapat dalam batas waktu, hasilnya `failed`.
- Servo di-attach hanya saat dispense, lalu di-detach (tidak ada getaran, hemat arus).
- Saat boot, servo TIDAK digerakkan.
- Konfigurasi per slot berasal dari katalog (`servo_type`, `home_deg`, `dispense_deg`, `hold_ms`, `run_ms`).
- Tidak ada sensor jatuh. Dispense dianggap berhasil setelah gerakan servo selesai (spec 9.1).

Tes wajib (acceptance 16b): satu transaksi memicu tepat satu siklus servo.

## 9. Offline (spec 10)

Aturan offline sama dengan Cashier. Lihat `SPEC_CASHIER.md` bagian 7, dengan perbedaan berikut:

- Vending memakai `price` dari katalog lokal. Server tetap menghitung ulang harga saat sync (spec 10.4).
- Setiap item antrean menyimpan `slot_no`, `product_id`, `price`, `offline_ts`, `ts_untrusted`,
  `dispense_result`, dan `pin_fail_events` (spec 10.3).
- Urutan offline: validasi aturan 1 sampai 7 (spec 10.2) lalu tulis antrean lalu jalankan servo lalu
  catat `dispense_result` di antrean.
- Stok lokal dikurangi saat dispense sukses (spec 9.4). Server tetap menang saat sync.
- Jika `dispense_result` = `failed` saat offline, kirim `failed` saat sync. Server mencatat PAYMENT lalu REFUND (`sync.py`).
- `dispense_result` = `null` atau `unknown` untuk Vending diterima oleh `/device/sync` (`sync.py` baris 304).
  Ini jalur yang dipakai untuk transaksi yang hasil servo-nya tidak diketahui.

Pengurangan stok lokal offline belum ditentukan rinciannya di spec. Lihat bagian 14 nomor 4.

## 10. Program wajib (library `firmware-common` dan modul Vending)

### 10.1 Sudah ada, dipakai ulang

| Modul | Lokasi | Dipakai untuk |
|---|---|---|
| `mgroup_util` | `firmware-common` | `parseInt64`, `toHex8`, `crc32` |
| `mgroup_offline_policy` | `firmware-common` | Rule 1 sampai 7 (spec 10.2) |
| `mgroup_member_cache` | `firmware-common` | Cache 100 member, `upsert`, `applyRemovals`, `recordPinFailure` |
| `mgroup_pending_queue` | `firmware-common` | Antrean append-only, `payload\|crc32` |
| `mgroup_pin_verifier` | `firmware-common` | PBKDF2 dan `verifyCachedPin` |
| `pins_vending.h` | `firmware-vending/include` | Pin ESP32-S3 |

### 10.2 Belum ada, wajib dibuat

| Modul | Lokasi usulan | Isi | Dasar spec |
|---|---|---|---|
| `net_manager` | `firmware-common` (logika murni) | Backoff reconnect, tangga eskalasi, backup SSID dan server | 11.2 |
| `status_led` | `firmware-common` (logika murni) | Pola solid, 5 Hz, 1 Hz, mati | 11.1 |
| `provisioning` | `firmware-common` (logika murni) | Setup Code, lockout 3x dan 5x, validasi form | 6.8, 9.7 |
| `ws_protocol` | `firmware-common` (logika murni) | Envelope, parser, builder | 13 |
| `keypad_fsm` | `firmware-common` (logika murni) | Debounce, mapping tombol, timeout | 9.1 |
| `txn_id` | `firmware-common` | Format `txn_uuid`, `boot_counter`, `seq` | 10.3 |
| `clock` | `firmware-common` | Validasi jam, NTP sejak boot | 10.2 rule 1 |
| `catalog_model` | `firmware-vending/core` (logika murni) | Parse katalog, pemetaan label `HABIS`/`TIDAK TERSEDIA` (bagian 6.2) | 9.4, 14.11 |
| `image_sync` | `firmware-vending/core` (logika murni) | Rencana unduh, hash, orphan, backoff, cek ruang | 9.4 |
| `dispenser` | `firmware-vending/core` | Interface `IDispenser`, mesin status siklus servo | 9.2 |
| `vend_fsm` | `firmware-vending/core` | Mesin status layar bagian 5, `state.json` | 9.5 |
| `state_store` | `firmware-vending/core` (logika murni) | Format `/queue/state.json`, pemulihan setelah reboot | 9.5 |
| `cache_crypto` | `firmware-common` | AES-256-GCM untuk `members.bin`, kunci dari NVS | 9.6 |
| `servo_driver` | adaptor ESP32 | PWM 50 Hz, attach, detach, mutex | 9.2 |
| `catalog_store` | adaptor ESP32 | Baca dan tulis `/catalog.json` atomik | 9.4 |
| `image_store` | adaptor ESP32 | Unduh `.part`, verifikasi SHA-256, rename atomik | 9.4 |
| `queue_store` | adaptor ESP32 | `pending.log` dengan `fsync`, sync | 10.3, 10.4 |
| `http_client` | adaptor ESP32 | Bearer, `X-Device-Id`, timeout, retry | 12 |
| `ws_client` | adaptor ESP32 | WebSocket, hello, ping 10 dtk, ack 5 dtk | 13 |
| `pbkdf2_esp` | adaptor ESP32 | mbedTLS PBKDF2 | 10.1 |
| `tft_ui` | adaptor ESP32 | Render layar grid, konfirmasi, PIN, status | 9.5, 9.6 |
| `rfid_rc522` | adaptor ESP32 | Baca UID | 9.5 |
| `setup_portal` | adaptor ESP32 | HTTP server AP | 9.7 |
| `main` | `firmware-vending/src` | Wiring semua modul | |

Aturan pemisahan: logika di `firmware-common` dan `core` tidak boleh memanggil API Arduino atau ESP-IDF.

## 11. Layar dan pesan

Teks dari `SPEC_CASHIER.md` bagian 11 berlaku. Tambahan untuk Vending: `HABIS`, `TIDAK TERSEDIA`,
`KOSONG`, `Mengeluarkan produk...`, dan `Produk gagal keluar. Saldo dikembalikan.` (lihat bagian 7.2).

## 12. REST API yang dipanggil Vending

Semua endpoint device memakai header:

```
Authorization: Bearer <device_token>
X-Device-Id: VND-001
Content-Type: application/json
```

Error berbentuk `{"error": {"code": "...", "message": "...", "details": {}}}` (berlaku untuk semua error
server, termasuk `HTTPException`).

### 12.1 Ringkasan

| Metode | Path | Dipakai untuk | Status |
|---|---|---|---|
| GET | `/api/v1/vending/catalog?since=` | Katalog (bagian 6) | Wajib |
| GET | `/api/v1/media/products/{file}` | Gambar produk (bagian 6.3) | Wajib |
| POST | `/api/v1/vending/payments` | Beli online (bagian 7) | Wajib |
| POST | `/api/v1/vending/payments/{txn_uuid}/dispense-result` | Hasil servo | Wajib |
| POST | `/api/v1/balance-check` | Cek saldo | Wajib |
| GET | `/api/v1/transactions/{txn_uuid}` | Cek status setelah timeout | Wajib |
| GET | `/api/v1/device/config` | Konfigurasi saat boot, termasuk `slot_count` | Wajib |
| POST | `/api/v1/device/heartbeat` | Status tiap 60 dtk | Wajib |
| POST | `/api/v1/device/sync` | Kirim antrean offline | Wajib |
| GET | `/api/v1/device/member-cache?since=` | Ambil cache member | Wajib |
| WS | `/ws/device` | Perubahan katalog, cache, dan status kartu | Wajib |

### 12.2 `POST /api/v1/vending/payments`

Request (`VendingPaymentRequest`, `extra=forbid`):

```json
{
  "txn_uuid": "VND-001-1-42-a1b2c3d4",
  "uid": "A1B2C3D4",
  "slot_no": 1,
  "ts": 1767830400,
  "pin": "4610"
}
```

| Field | Aturan |
|---|---|
| `txn_uuid` | 1 sampai 64 karakter. Usul: maksimal 36 (lihat bagian 14 nomor 2) |
| `uid` | Hex kapital, 8, 14, atau 20 karakter |
| `slot_no` | Integer 1 sampai 16 (slot aktif sampai `slot_count`) |
| `ts` | Epoch detik. Selisih dengan jam server maksimal 300 detik |
| `pin` | Tepat 4 digit |

Harga tidak dikirim dari perangkat. Server menentukan harga dari slot.

Response 200 (`VendingPaymentResponse`):

```json
{
  "txn_uuid": "VND-001-1-42-a1b2c3d4",
  "status": "PENDING_DISPENSE",
  "slot_no": 1,
  "product_id": 3,
  "product_name": "Air Mineral 600ml",
  "amount": 4000,
  "member_code": "MG-A00001",
  "balance_after": 96000,
  "occurred_at_utc": "2026-12-08T10:00:00Z"
}
```

Error penting: `INVALID_PIN`, `CARD_LOCKED`, `CARD_INACTIVE`, `CARD_UNKNOWN`, `MEMBER_SUSPENDED`,
`INSUFFICIENT_BALANCE`, `OUT_OF_STOCK` (stok nol atau tertahan), `PRODUCT_INACTIVE`, `DEVICE_BUSY`,
`CLOCK_SKEW`, `VALIDATION_ERROR` (slot kosong atau tidak ditemukan, HTTP 422).

Idempotensi: `txn_uuid` yang sama dengan payload yang sama mengembalikan hasil asli. Payload berbeda ditolak.

### 12.3 `POST /api/v1/vending/payments/{txn_uuid}/dispense-result`

Request (`DispenseResultRequest`): `{"result": "ok"}` atau `{"result": "failed"}`. Nilai lain ditolak.

Response 200 (`DispenseResultResponse`):

```json
{
  "txn_uuid": "VND-001-1-42-a1b2c3d4",
  "status": "COMPLETED",
  "slot_no": 1,
  "stock_after": 11
}
```

- `ok` mengubah status ke `COMPLETED` dan mengurangi stok. `stock_after` berisi stok setelah pengurangan.
- `failed` mengubah status ke `DISPENSE_FAILED` lalu membuat refund otomatis.
- Panggilan ulang `ok` pada transaksi yang sudah `COMPLETED` dibalas sukses dengan `status` `COMPLETED`
  dan `stock_after` kosong (`null`). Ini aman untuk di-retry.
- Status lain yang tidak cocok ditolak dengan `VALIDATION_ERROR` 409.
- Transaksi tidak ada, atau milik perangkat lain, ditolak dengan `VALIDATION_ERROR` 404 ("Transaksi tidak ditemukan").

### 12.4 `POST /api/v1/balance-check`

Sama dengan `SPEC_CASHIER.md` bagian 12.4.

### 12.5 `GET /api/v1/transactions/{txn_uuid}`

Sama dengan `SPEC_CASHIER.md` bagian 12.5.

### 12.6 `GET /api/v1/device/config`

Untuk Vending `slot_count` terisi dan `catalog_version` terisi. `mode` bernilai `null`.

```json
{
  "device_id": "VND-001",
  "name": "Vending Lobi",
  "type": "vending",
  "mode": null,
  "slot_count": 5,
  "offline_enabled": true,
  "offline_txn_max": 30000,
  "offline_card_cap": 50000,
  "offline_hold_mode": "soft",
  "offline_max_window_h": 24,
  "offline_queue_max": 500,
  "catalog_version": 7,
  "server_time_utc": "2026-12-08T10:00:00Z",
  "device_config_overrides": {}
}
```

### 12.7 `POST /api/v1/device/heartbeat`

Request (`DeviceHeartbeatRequest`, `extra=ignore`). Vending mengisi field gambar:

```json
{
  "fw_version": "0.1.0",
  "hw_mac": "24:6F:28:AA:BB:CC",
  "mode": "vending",
  "uptime": 3600,
  "rssi": -58,
  "free_heap": 210000,
  "queue_len": 0,
  "reconnect_count": 0,
  "catalog_version": 7,
  "images_ok": 5,
  "images_total": 5,
  "image_error": null,
  "fs_free_kb": 4200
}
```

Response (`DeviceHeartbeatResponse`): `{"ok": true, "server_time_utc": "...", "catalog_version": 8, "sync_required": false}`.
Jika `catalog_version` dari server lebih baru dari yang dimiliki perangkat, unduh katalog sekarang.
Jika `sync_required` bernilai `true`, jalankan sync sekarang.

Field `has_drop_sensor` tidak ada di heartbeat (lihat bagian 14 nomor 5).

### 12.8 `POST /api/v1/device/sync`

Sama dengan `SPEC_CASHIER.md` bagian 12.9, dengan perbedaan untuk Vending:

- `slot_no` dan `product_id` diisi. `manual_amount` kosong.
- `price` harus lebih besar dari 0. Gunakan harga dari katalog saat transaksi terjadi.
- `dispense_result` diisi `ok`, `failed`, atau `unknown` (`null` diterima juga untuk Vending).

Contoh:

```json
{
  "batch_uuid": "batch-VND-001-3",
  "items": [
    {
      "txn_uuid": "VND-001-1-45-d4e5f6a7",
      "uid": "A1B2C3D4",
      "slot_no": 2,
      "product_id": 4,
      "price": 5000,
      "offline_ts": 1767830600,
      "ts_untrusted": 1767830600,
      "dispense_result": "ok",
      "pin_fail_events": 0
    }
  ]
}
```

Response: bentuk sama dengan `SPEC_CASHIER.md` bagian 12.9.

### 12.9 `GET /api/v1/device/member-cache?since=`

Sama dengan `SPEC_CASHIER.md` bagian 12.10.

## 13. WebSocket `/ws/device`

Envelope, urutan koneksi, dan tipe pesan sama dengan `SPEC_CASHIER.md` bagian 13. Perbedaan untuk Vending:

| Tipe server ke device | Tindakan Vending |
|---|---|
| `catalog.changed` | Ack. Unduh katalog dengan `since` sekarang (bagian 6.4) |
| `cache.invalidate` | Ack. Sinkronkan `member-cache` |
| `cache.update` | Ack. Perbarui entri lokal |
| `card.status_changed` | Ack. Perbarui `card_status` |
| `config.changed` | Ack. Panggil `GET /device/config` |
| `force_disconnect` | Lihat `SPEC_CASHIER.md` bagian 13.4 (usulan, perlu konfirmasi) |
| `bind.*` | Tidak dipakai Vending. Balas `bind.error` dengan `code = "BIND_FAILED"` (usulan) |

Tipe `status` dari device: `idle` atau `busy`. Vending `busy` saat `PAY_SEND`, `DISPENSING`, dan `REPORT`.

## 14. Selisih dan hal yang perlu diputuskan

| # | Temuan | Dampak | Usulan |
|---|---|---|---|
| 1 | `POST .../dispense-result` hanya menerima `ok` atau `failed`. Spec 9.5 meminta `unknown` dilaporkan saat boot | Setelah reboot saat `PENDING_DISPENSE`, perangkat tidak bisa melapor `unknown` lewat REST | Pilihan A: tidak melapor, biarkan refund otomatis 2 menit (sesuai spec, tetapi refund bisa terjadi walau produk sudah keluar). Pilihan B: laporkan lewat `/device/sync` pada sync berikutnya (server sudah menerima `unknown`). Perlu keputusan owner |
| 2 | `txn_uuid` di `VendingPaymentRequest` boleh 64, di `SyncItem` maksimal 36 | Sama dengan Cashier | Firmware memakai maksimal 36 karakter |
| 3 | `is_active` di katalog menggabungkan produk nonaktif dan stok tertahan. Spec memisahkan `HABIS` dan `TIDAK TERSEDIA` | Layar bisa salah label | Usul: server menambah field `product_active` dan `stock_available` (`stock - reserved_stock`) di katalog. Perubahan ini menyentuh server, perlu persetujuan |
| 4 | Spec tidak merinci pengurangan stok lokal saat offline | Tampilan stok bisa berbeda dengan server sampai sync | Usul: kurangi stok lokal saat dispense sukses. Server tetap menang saat sync. Tidak ada perubahan server |
| 5 | `has_drop_sensor` ada di spec 9.7 sebagai field portal, tetapi tidak ada di server dan tidak dikirim ke server | Tidak jelas apakah field ini memengaruhi alur | Usul: simpan di `config.json` lokal, nilai `false` untuk v1.3. Tidak perlu di server |
| 6 | `DeviceConfigResponse` tidak memuat `topup_min` atau `topup_max`. Ini khusus Cashier | Tidak berlaku untuk Vending | Tidak perlu tindakan Vending |
| 7 | Spec 9.3 menyediakan `app1` (partisi OTA), tetapi spec 17 menulis "no OTA in v1.3" | Ruang flash terbuang | Ikuti spec: partisi tetap disediakan, OTA tidak diimplementasikan |
| 8 | `MEDIA_URL_PREFIX` belum diverifikasi nilainya. Dokumen ini memakai `<MEDIA_URL_PREFIX>` | Firmware bisa salah membangun URL gambar | Gunakan `image_url` apa adanya dari katalog. Jangan membangun URL sendiri |

Keputusan 1 adalah yang paling penting karena menyangkut uang pembeli. Saya merekomendasikan pilihan B
setelah dikonfirmasi owner. Keputusan 3 menyentuh server, jadi perlu persetujuan sebelum dikerjakan.

## 15. Build, uji, dan penerimaan

### 15.1 Uji host (wajib lulus sebelum flash)

```bash
make -C firmware-common/test/native test
make -C firmware-cashier/test/native test
```

Untuk `firmware-vending`, folder `test/native` belum ada. Harus dibuat dengan pola yang sama seperti Cashier.

### 15.2 Kriteria penerimaan Vending (spec 16, bagian firmware)

- Build `pio run` tanpa warning kritis. Tidak ada nomor GPIO di luar `pins_vending.h` (16.12).
- Logika murni teruji di `pio test -e native`: state machine, parser protokol, antrean, verifier PIN,
  aturan offline 10.2, tangga reconnect 11.2, pola LED 11.1, dan `ServoDispenser` positional
  (0 ke 90 derajat, tahan, lalu kembali ke 0; satu siklus per produk) (16.13).
- Acceptance 16b: satu transaksi vending memicu tepat satu siklus servo.
- Simulator `device_simulator.py` (16.14): beli online, offline lalu sync, binding tidak dipakai,
  katalog berubah lewat WS, gambar gagal verifikasi tidak merusak gambar lama (acceptance 24 di server).
- README: cara build, flash, provisioning, tabel kabel, dan cara memulihkan Setup Code yang hilang (16.15).
- Local Setup Portal diuji di host (16.16).

### 15.3 Urutan kerja yang disarankan

1. `net_manager`, `status_led`, `keypad_fsm`, `ws_protocol`, `txn_id`, `clock`, `cache_crypto`, dengan tes host.
2. `catalog_model`, `image_sync`, `dispenser` (logika murni), `vend_fsm`, `state_store`, dengan tes host.
3. `provisioning` (logika murni) dengan tes host.
4. Adaptor: NVS, LittleFS, HTTP, WS, TFT, RC522, keypad, servo, LED.
5. `main.cpp`: menghubungkan semua modul.
6. `setup_portal`.
7. Simulator dan uji di perangkat sungguhan.

Urutan ini mengikuti prinsip yang sama dengan Cashier: logika bisa diuji di host sebelum hardware tersedia.

## 16. Referensi kode

| Kode | Fungsi |
|---|---|
| `server/app/routers/vending.py` | `/vending/catalog`, `/vending/payments`, `/vending/payments/{txn_uuid}/dispense-result` |
| `server/app/services/vending.py` | `build_catalog`, `process_payment`, `dispense_result` |
| `server/app/services/vending_stock.py` | `reserved_stock` dan `vending_reserved` |
| `server/app/schemas/vending.py` | Kontrak request dan response |
| `server/app/routers/media.py` | `GET /api/v1/media/products/{file}` |
| `server/app/routers/device.py` | `/device/config`, `/device/heartbeat` |
| `server/app/routers/sync.py` | `/device/sync`, `/device/member-cache` |
| `server/app/services/sync.py` | Penanganan `dispense_result` dan `unknown` saat sync |
| `server/app/ws/handlers.py` | Urutan hello, ping, status, ack |
| `firmware-vending/include/pins_vending.h` | Pin ESP32-S3 |
| `SPEC_CASHIER.md` | Bagian yang sama untuk Cashier (koneksi, offline, cek saldo) |
