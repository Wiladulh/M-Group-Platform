# SPEC_CASHIER: Spesifikasi Firmware Cashier (ESP32-WROOM-32)

Dokumen ini adalah panduan kerja untuk menulis firmware Cashier. Sumber kebenaran tetap
`m-group-platform-spec.md` (v1.5). Dokumen ini merangkum bagian yang dibutuhkan firmware, memberi
daftar API yang harus dipanggil beserta bentuk request dan response dari kode server yang sudah
dibangun, dan menunjukkan modul yang wajib ada.

Jika dokumen ini bertentangan dengan spec, spec yang berlaku. Jika bertentangan dengan kode server,
kode server yang berlaku, lalu catat selisihnya di bagian 14.

---

## 1. Cakupan

Firmware Cashier dipakai petugas kasir untuk:

| Mode | Fitur | Koneksi |
|---|---|---|
| `manual` | Bayar (A), Cek Saldo (B), Top-up oleh operator (C) | Online utama, offline untuk Bayar saja |
| `scanner` | Menerima perintah binding kartu dari server (Bagian 7 spec) dan Cek Saldo | Online wajib |

- Satu firmware untuk dua mode. Mode dibaca dari `config.json` (LittleFS) dan dapat diubah lewat
  Local Setup Portal, serta ikut `device_config_overrides` dari `GET /api/v1/device/config`.
- Cek Saldo hanya online. Saldo tidak pernah ditampilkan dari cache (spec 6.6 dan 8).
- Top-up, Binding, dan Reset PIN hanya online (spec 6.6).
- Layar Cashier hanya menampilkan informasi. Cashier tidak menampilkan katalog produk.

## 2. Sumber dan tautan

| Topik | Sumber |
|---|---|
| Pin ESP32-WROOM-32 | `include/pins_cashier.h` (satu-satunya file yang boleh berisi nomor GPIO) |
| Alur bayar, offline, cek saldo, top-up | spec 6.5 sampai 6.7, 8, 10 |
| Provisioning dan Setup Code | spec 6.8 |
| Partisi flash | spec 6.9 |
| Binding kartu | spec 7 |
| Protokol WebSocket | spec 13 |
| LED dan reconnect | spec 11 |
| Kode server | `server/app/routers/payments.py`, `topups.py`, `device.py`, `sync.py`, `server/app/ws/*`, `server/app/schemas/*` |
| Logika bayar yang sudah jadi | `firmware-cashier/core/cashier_pay.{h,cpp}` (host test di `test/native`) |
| Logika offline bersama | `firmware-common/` (lihat bagian 10) |

## 3. Hardware (ringkasan spec 6.1 dan 6.2)

| Komponen | Pin | Catatan |
|---|---|---|
| OLED SSD1306 128x64 I2C | SDA=21, SCL=22, alamat 0x3C | |
| RFID RC522 (VSPI) | SS=5, SCK=18, MOSI=23, MISO=19, RST=27 | |
| Keypad row (output) | 32, 25, 4, 0 | GPIO0 dan GPIO5 adalah strapping. Semua baris HIGH sejak awal `setup()` |
| Keypad col (input pull-up) | 26, 33, **17**, **16** | Col3 dan Col4 sudah dipindah (spec 6.2) |
| LED status hijau | 13 (anoda lewat 330 Ω) | Pola di bagian 13 |
| Buzzer aktif (opsional) | 14 | Firmware tetap jalan jika tidak terpasang |

Aturan keras:
- Tidak boleh ada nomor GPIO di luar `pins_cashier.h`.
- GPIO 34, 35, 36, 39 tidak dipakai. GPIO 6 sampai 11 (flash) dilarang.
- Firmware memberi peringatan serial jika sebuah kolom keypad selalu LOW saat boot.

Tata letak keypad (spec 6.3):

```
1 2 3 A      A = Bayar      B = Cek Saldo
4 5 6 B      C = Top-up     D = Batal/Kembali
7 8 9 C      * = hapus satu digit
. 0 # D      # = OK/Enter
```

Pemindaian keypad tiap 10 ms, debounce 30 ms. RFID di-poll tiap 100 ms hanya saat menunggu kartu.
Setiap layar input punya timeout idle 30 detik, lalu kembali ke layar utama.

## 4. Konfigurasi dan penyimpanan

### 4.1 `config.json` (LittleFS)

```json
{
  "device_id": "CSH-001",
  "server_url": "http://192.168.1.10:8000",
  "server_url_fallback": "http://mgroup.local:8000",
  "wifi": [{"ssid": "...", "pass": "..."}],
  "mode": "manual"
}
```

Device Key (`device_token`) disimpan di NVS, tidak di `config.json`, dan tidak pernah ditampilkan di portal.

### 4.2 Partisi (spec 6.9, 4 MB)

| Partisi | Ukuran | Isi |
|---|---|---|
| nvs | 20 KB | Device Key, hash Setup Code, `boot_counter`, `seq`, penghitung lockout |
| otadata | 8 KB | Disediakan, OTA tidak dipakai di v1.3 |
| app0 | 2 MB | Firmware |
| littlefs | ~1.9 MB | `/config.json`, `/cache/members.bin`, `/queue/pending.log` |

### 4.3 Yang masuk NVS

| Kunci | Isi |
|---|---|
| `device_token` | Device Key, Bearer token |
| `setup_hash`, `setup_salt` | PBKDF2 hash Setup Code (portal) |
| `boot_counter`, `seq` | Monotonic, untuk membuat `txn_uuid` (spec 10.3) |
| `reboot_count_10m` | Batas restart 1x per 10 menit (spec 11.2) |
| `setup_fail` | Penghitung gagal Setup Code dan waktu kunci |
| `last_sync_ts` | Waktu sync sukses terakhir (dasar rule 6 spec 10.2) |

## 5. Mesin status layar

| State | Masuk | Keluar |
|---|---|---|
| `BOOT` | Power on | `UNCONFIGURED` atau `MAIN` |
| `UNCONFIGURED` | Belum ada `config.json` atau Device Key | `PORTAL` |
| `PORTAL` | Setup Code benar, atau tahan `D`+`*` 5 detik | `MAIN` setelah Save and Reboot |
| `MAIN` | Layar utama (`A:Bayar B:Saldo C:TopUp`) | semua alur di bawah |
| `PAY_AMOUNT` | `A` di MAIN, mode manual | `PAY_CARD` setelah `#` |
| `PAY_CARD` | Nominal dikonfirmasi, tampil `Total Rp X / Tempel kartu` | `PAY_PIN` (kartu terbaca) atau `MAIN` (timeout 30 dtk) |
| `PAY_PIN` | Kartu terbaca. Tampil `Masukkan PIN` | `PAY_SEND` setelah 4 digit dan `#` |
| `PAY_SEND` | POST `/payments`, lalu retry atau cek status | `PAY_RESULT` atau masuk jalur offline |
| `PAY_RESULT` | Sukses, gagal, atau `STATUS TIDAK PASTI` | `MAIN` (tombol apa pun, atau timeout) |
| `BAL_CARD` | `B` di MAIN | `BAL_PIN` |
| `BAL_PIN` | Kartu terbaca | `BAL_RESULT` |
| `BAL_RESULT` | Tampil nama dan saldo 10 detik | `MAIN` |
| `TOPUP_OP_CODE` | `C` di MAIN, mode manual | `TOPUP_OP_PIN` atau `MAIN` (`Belum ada operator`) |
| `TOPUP_OP_PIN` | Kode operator diisi | `TOPUP_AMOUNT` |
| `TOPUP_AMOUNT` | PIN operator 6 digit diisi | `TOPUP_CARD` |
| `TOPUP_CARD` | Nominal diisi (kelipatan 1.000) | `TOPUP_PIN` |
| `TOPUP_PIN` | Kartu terbaca, PIN member 4 digit | `TOPUP_SEND` |
| `TOPUP_SEND` | POST `/topups` | `TOPUP_RESULT` |
| `TOPUP_RESULT` | Sukses atau pesan error | `MAIN` |
| `BIND_*` | `bind.start` dari server, atau mode scanner | `MAIN` (selesai, batal, atau timeout) |
| `SETUP_CODE` | Tahan `D`+`*` 5 detik di MAIN | `PORTAL` (benar) atau `MAIN` (3 kali salah = kunci 5 menit) |
| `DEVICE_BUSY` | Bind masuk saat transaksi berjalan | Balas `DEVICE_BUSY` ke server |

Aturan:
- Saat state transaksi (`PAY_*`, `TOPUP_*`, `BIND_*`) aktif, perintah server yang masuk dijawab
  `bind.error` dengan `DEVICE_BUSY` (spec 6.4). Status dilaporkan lewat WS `status` dengan `state=busy`.
- Saat `PORTAL` aktif, transaksi dinonaktifkan (spec 6.8).
- LED tidak boleh diblokir oleh state apa pun. Jalankan di task atau timer terpisah (spec 11.1).

## 6. Alur bayar (manual, online) (spec 6.5)

1. `A` lalu nominal (maksimal 8 digit) lalu `#`. Nominal harus lebih besar dari 0.
2. Tampil `Total Rp X / Tempel kartu`. Tunggu kartu 30 detik.
3. Kartu terbaca. Tampil `Masukkan PIN`. Firmware mengirim UID dan PIN ke `POST /api/v1/payments`.
4. Buat `txn_uuid` baru sebelum request pertama (format di bagian 12.3).
5. Hasil:
   - Sukses: tampil nama, nominal, sisa saldo, beep.
   - Error: tampil pesan dari bagian 13 (saldo tidak cukup, kartu tidak aktif, PIN salah dengan sisa percobaan, dan seterusnya).
6. Request timeout: kirim ulang dengan `txn_uuid` yang SAMA, maksimal 3 kali dalam 15 detik
   (`kMaxSendAttempts = 3`, `kSendWindowMs = 15000`).
7. Jika masih tidak ada balasan: `GET /api/v1/transactions/{txn_uuid}`.
   - Jika status ditemukan: tampilkan hasil itu.
   - Jika status tidak diketahui dan jalur offline memenuhi syarat (bagian 7): bayar offline.
   - Jika tidak memenuhi: tampil `STATUS TIDAK PASTI, hubungi admin` beserta `txn_uuid`.
   - Jangan pernah tampilkan "gagal" sebelum status dipastikan.

Implementasi referensi: `firmware-cashier/core/cashier_pay.cpp`, metode `CashierPay::pay`.
Adaptor ESP32 hanya mengisi `ServerLink`, `Clock`, dan `PinVerifier` (bagian 10).

## 7. Alur offline Bayar (spec 6.6, 10.2)

Jalur offline hanya untuk Bayar. Syarat, dicek berurutan, semua harus benar:

| # | Syarat | Pesan jika gagal |
|---|---|---|
| 1 | `offline_enabled=true` dan jam valid (NTP sukses sejak boot, atau dari RTC/NVS) | `Jam tidak valid` |
| 2 | UID ada di cache dan `card_status == ACTIVE` | `Kartu tidak aktif` / `Kartu tidak terdaftar` |
| 3 | Entri tidak terkunci lokal, dan PIN cocok dengan `pin_verifier` | `PIN salah` / `Kartu terkunci. Hubungi admin` |
| 4 | Nominal `<= offline_txn_max` (default 30.000) | `Nominal > batas offline` |
| 5 | `offline_spent_local(uid) + nominal <= offline_allowance` | `Saldo/limit offline tidak cukup` |
| 6 | `now - last_sync_ts <= offline_max_window_h` (default 24 jam) | `Mode offline kedaluwarsa` |
| 7 | Panjang antrean `< offline_queue_max` (default 500) | `Antrean penuh` |

Catatan implementasi:
- Rule 3 dijaga di `CashierPay::offlinePath`. Entri tanpa `pinVerifier` atau `pinSalt` tidak pernah
  lolos, meskipun callback PIN mengembalikan true (sudah diuji di `testOfflineRefusedWithoutVerifier`).
- PIN offline salah tercatat di `local_fail_count` (`recordPinFailure`). Pada 3 kali salah, entri
  dikunci sampai server mengizinkan (spec 10.2 poin 3).
- Setelah transaksi offline diterima, tulis ke `/queue/pending.log` dengan `fsync` (spec 10.3) sebelum
  menampilkan sukses.
- Layar wajib menampilkan `MODE OFFLINE` dan label sisa saldo perkiraan.

## 8. Cek Saldo (online saja) (spec 8)

1. `B` lalu tap kartu lalu PIN 4 digit.
2. `POST /api/v1/balance-check`.
3. Tampil nama dan saldo selama 10 detik atau sampai tombol apa pun.
4. Offline: layar `Butuh server`. Cache tidak pernah dipakai untuk menampilkan saldo.
5. Tidak ada riwayat di perangkat. Server mencatat `audit_logs` (`balance_check`), tanpa nominal.

## 9. Top-up (manual, online) (spec 6.7)

1. `C`. Jika tidak ada operator terikat, tampil `Belum ada operator`.
2. Kode operator (angka) lalu `#`.
3. PIN operator 6 digit (ditampilkan `*`) lalu `#`.
4. Nominal: bilangan bulat positif, kelipatan 1.000. Tidak ada batas minimum atau maksimum (keputusan v1.5).
5. Tap kartu member, lalu PIN member 4 digit.
6. `POST /api/v1/topups`.
7. Hasil: tampil nama member, nominal, saldo sebelum dan sesudah. Error sesuai bagian 13.

Catatan: server tidak mengirim batas top-up. `topup_min` dan `topup_max` sudah dihapus (keputusan v1.5).

## 10. Program wajib (library `firmware-common` dan modul Cashier)

Status per modul berdasarkan repo saat dokumen ini ditulis.

### 10.1 Sudah ada, dipakai ulang

| Modul | Lokasi | Dipakai untuk |
|---|---|---|
| `mgroup_util` | `firmware-common/include,src` | `parseInt64`, `toHex8`, `crc32` |
| `mgroup_offline_policy` | `firmware-common` | `evaluateOfflinePay`, rule 1 sampai 7 (spec 10.2) |
| `mgroup_member_cache` | `firmware-common` | 100 entri, `upsert`, `applyRemovals`, `recordPinFailure`, state CRC |
| `mgroup_pending_queue` | `firmware-common` | Append-only `payload\|crc32`, `offline_spent_local` |
| `mgroup_pin_verifier` | `firmware-common` | SHA-256, HMAC, PBKDF2 (20.000 iterasi), `verifyOfflinePin`, `verifyCachedPin` |
| `cashier_pay` | `firmware-cashier/core` | Alur bayar lengkap (bagian 6 dan 7) |
| `pins_cashier.h` | `firmware-cashier/include` | Pin ESP32-WROOM-32 |

### 10.2 Belum ada, wajib dibuat

| Modul | Lokasi usulan | Isi | Dasar spec |
|---|---|---|---|
| `net_manager` | `firmware-common/include,src` (logika murni) | State reconnect, backoff 1, 2, 4, 8, 15 dtk, tangga eskalasi 30 dtk, 2 mnt, 5 mnt, 10 mnt | 11.2 |
| `status_led` | `firmware-common` (logika murni) | Pola solid, 5 Hz, 1 Hz, mati | 11.1 |
| `provisioning` | `firmware-common` (logika murni) | Setup Code 8 digit, lockout 3x dan 5x, pergantian Setup Code, validasi form | 6.8 |
| `ws_protocol` | `firmware-common` (logika murni) | Parser dan builder envelope `{v,id,type,ts,data}`, validasi tipe pesan | 13 |
| `device_state` | `firmware-cashier/core` | Mesin status layar bagian 5 | 6.4 |
| `keypad_fsm` | `firmware-common` (logika murni) | Debounce 30 dtk, pemindaian 10 dtk, tombol ke karakter, timeout idle 30 dtk | 6.3 |
| `txn_id` | `firmware-common` | Format `txn_uuid`, `boot_counter` dan `seq` dari NVS | 10.3 |
| `clock` | `firmware-common` | Validasi jam, NTP sukses sejak boot | 10.2 rule 1 |
| `cache_store` | adaptor ESP32 | Simpan dan baca `members.bin` ke LittleFS, atomic | 10.1 |
| `queue_store` | adaptor ESP32 | Tulis `pending.log` dengan `fsync`, dan terapkan hasil sync | 10.3, 10.4 |
| `http_client` | adaptor ESP32 | Bearer token, `X-Device-Id`, timeout, retry, `ServerLink` | 12 |
| `ws_client` | adaptor ESP32 | WebSocket, `hello`, `ping` tiap 10 dtk, `ack` dalam 5 dtk | 13 |
| `pbkdf2_esp` | adaptor ESP32 | mbedTLS PBKDF2 untuk `PinVerifier` | 10.1 |
| `oled_ui` | adaptor ESP32 | Render layar dari state | 6.3, 14.14 |
| `rfid_rc522` | adaptor ESP32 | Baca UID (8, 14, atau 20 hex) | 6.5 |
| `buzzer` | adaptor ESP32 | Beep opsional, aman jika tidak terpasang | 6.1 |
| `setup_portal` | adaptor ESP32 | HTTP server AP `192.168.4.1` untuk konfigurasi | 6.8 |
| `main` | `firmware-cashier/src` | Wiring semua modul | |

Aturan pemisahan: logika di `firmware-common` dan `core` tidak boleh memanggil API Arduino atau ESP-IDF.
Hanya adaptor yang boleh menyentuh hardware. Logika harus teruji di host lewat `test/native`.

## 11. Layar dan pesan (spec 14.14, teks Indonesia)

Pesan error dari server dipakai apa adanya di field `error.message`. Firmware memetakan kode berikut
ke layar bila perlu:

| Kode | Pesan |
|---|---|
| `INSUFFICIENT_BALANCE` | Saldo tidak cukup |
| `INVALID_PIN` | PIN salah. Sisa percobaan: N |
| `CARD_LOCKED` | Kartu terkunci. Hubungi admin |
| `CARD_INACTIVE` | Kartu tidak aktif |
| `CARD_UNKNOWN` | Kartu tidak terdaftar |
| `MEMBER_SUSPENDED` | Member nonaktif |
| `CLOCK_SKEW` | Jam perangkat tidak sinkron. Hubungi admin. |
| `DUPLICATE_TXN` | Transaksi duplikat |
| `DEVICE_BUSY` | Perangkat sedang sibuk |
| `DEVICE_REVOKED` | Perangkat tidak diizinkan |
| `OPERATOR_INVALID` | Kode atau PIN operator salah |
| `OPERATOR_LOCKED` | Operator terkunci sementara |
| `BIND_CONFLICT` | Sesi binding bertabrakan atau kartu sudah terdaftar |
| `BIND_FAILED` | Proses binding gagal |
| `VALIDATION_ERROR` | Permintaan tidak valid (`{detail}`) |

Teks layar tambahan dari spec: `Silahkan tempelkan kartu`, `Buat PIN 4 digit`, `Ulangi PIN`,
`Kartu sudah terdaftar`, `Belum ada operator`, `Butuh server`, `MODE OFFLINE`,
`Nominal > batas offline`, `Mode offline kedaluwarsa`, `STATUS TIDAK PASTI, hubungi admin`,
`Kode Setup:`.

## 12. REST API yang dipanggil Cashier

Semua endpoint device memakai header:

```
Authorization: Bearer <device_token>
X-Device-Id: CSH-001
Content-Type: application/json
```

Base URL: `server_url`, lalu `server_url_fallback`, lalu `http://mgroup.local:8000` (spec 11.2).

Pemetaan error: semua error berbentuk `{"error": {"code": "...", "message": "...", "details": {}}}`.
Handler error server membungkus `DomainError`, error validasi, dan `HTTPException` dengan bentuk ini.
Firmware harus membaca `error.code` dan `error.message`, bukan HTTP status saja.

### 12.1 Ringkasan

| Metode | Path | Dipakai untuk | Status |
|---|---|---|---|
| POST | `/api/v1/payments` | Bayar online (bagian 6) | Wajib |
| GET | `/api/v1/transactions/{txn_uuid}` | Cek status setelah timeout | Wajib |
| POST | `/api/v1/balance-check` | Cek saldo (bagian 8) | Wajib |
| POST | `/api/v1/topups` | Top-up (bagian 9) | Wajib |
| GET | `/api/v1/device/config` | Konfigurasi saat boot dan Test Connection | Wajib |
| POST | `/api/v1/device/heartbeat` | Status tiap 60 dtk (disarankan) | Wajib |
| POST | `/api/v1/device/sync` | Kirim antrean offline | Wajib |
| GET | `/api/v1/device/member-cache?since=` | Ambil cache member | Wajib |
| WS | `/ws/device` | Binding, perubahan cache, dan status kartu | Wajib |

### 12.2 `POST /api/v1/payments`

Request (`PaymentRequest`, `extra=forbid`):

```json
{
  "txn_uuid": "CSH-001-1-42-a1b2c3d4",
  "uid": "A1B2C3D4",
  "amount": 4000,
  "ts": 1767830400,
  "pin": "4610"
}
```

| Field | Aturan |
|---|---|
| `txn_uuid` | 1 sampai 36 karakter. Gunakan format bagian 12.3 |
| `uid` | Hex kapital, 8, 14, atau 20 karakter |
| `amount` | Integer > 0 |
| `ts` | Epoch detik. Selisih dengan jam server maksimal 300 detik |
| `pin` | Tepat 4 digit |

Response 200 (`PaymentResponse`):

```json
{
  "txn_uuid": "CSH-001-1-42-a1b2c3d4",
  "member_code": "MG-A00001",
  "full_name": "Member Test",
  "amount": 4000,
  "balance_before": 100000,
  "balance_after": 96000,
  "status": "COMPLETED",
  "occurred_at_utc": "2026-12-08T10:00:00Z"
}
```

Error penting: `INVALID_PIN` (memuat `details.attempts_left`), `CARD_LOCKED`, `CARD_INACTIVE`,
`CARD_UNKNOWN`, `MEMBER_SUSPENDED`, `INSUFFICIENT_BALANCE`, `CLOCK_SKEW`, `DUPLICATE_TXN`.

Idempotensi: `txn_uuid` yang sama dengan payload yang sama mengembalikan hasil asli, tidak mendebit dua
kali (acceptance 1). `txn_uuid` yang sama dengan payload berbeda ditolak.

### 12.3 Format `txn_uuid`

Spec 10.3: `<device_id>-<boot_counter>-<seq>-<rand8>`, contoh `CSH-001-1-42-a1b2c3d4`.
Panjangnya maksimal 36 karakter. Batas ini berlaku di semua request, sama dengan `SyncItem` (keputusan v1.5).

### 12.4 `POST /api/v1/balance-check`

Request (`BalanceCheckRequest`): `{"uid": "A1B2C3D4", "pin": "4610", "ts": 1767830400}`

Response 200 (`BalanceCheckResponse`):

```json
{
  "member_code": "MG-A00001",
  "full_name": "Member Test",
  "balance": 96000,
  "as_of_utc": "2026-12-08T10:00:00Z"
}
```

Error: `INVALID_PIN`, `CARD_LOCKED`, `CARD_INACTIVE`, `CARD_UNKNOWN`, `MEMBER_SUSPENDED`, `CLOCK_SKEW`.
Tidak membuat baris ledger.

### 12.5 `GET /api/v1/transactions/{txn_uuid}`

Response 200 (`TransactionStatusResponse`):

```json
{
  "txn_uuid": "CSH-001-1-42-a1b2c3d4",
  "type": "PAYMENT",
  "direction": "DEBIT",
  "amount": 4000,
  "status": "COMPLETED",
  "balance_before": 100000,
  "balance_after": 96000,
  "occurred_at_utc": "2026-12-08T10:00:00Z",
  "reject_reason": null
}
```

Status yang muncul di kode server: `COMPLETED`, `REJECTED`, `PENDING_DISPENSE`, `DISPENSE_FAILED`.
Hanya perangkat yang membuat transaksi yang boleh melihat hasilnya. Perangkat lain menerima error
`VALIDATION_ERROR` ("Transaksi tidak ditemukan"). Jika error ini terjadi sampai tiga kali percobaan
atau tidak ada balasan sama sekali, anggap status tidak diketahui (bagian 6 langkah 7).

### 12.6 `POST /api/v1/topups`

Request (`TopupRequestPayload`, `extra=forbid`, angka harus JSON integer):

```json
{
  "txn_uuid": "CSH-001-1-43-b2c3d4e5",
  "uid": "A1B2C3D4",
  "amount": 15000,
  "operator_no": 1,
  "operator_pin": "123456",
  "pin": "4610",
  "ts": 1767830400
}
```

Response 200 (`TopupResponse`):

```json
{
  "txn_uuid": "CSH-001-1-43-b2c3d4e5",
  "member_code": "MG-A00001",
  "full_name": "Member Test",
  "amount": 15000,
  "balance_before": 96000,
  "balance_after": 111000,
  "status": "COMPLETED",
  "occurred_at_utc": "2026-12-08T10:01:00Z",
  "operator_code": 1,
  "operator_name": "Operator Satu",
  "device_id": "CSH-001"
}
```

Error: `OPERATOR_INVALID` (memuat `attempts_left`), `OPERATOR_LOCKED` (5 kali salah, 15 menit),
`INVALID_PIN` (member), `CLOCK_SKEW`, `VALIDATION_ERROR` (nominal bukan kelipatan 1.000,
atau member tidak aktif), `CARD_*`, `MEMBER_SUSPENDED`.

Operator harus aktif dan terikat ke Cashier ini. Jika tidak, server menolak dengan `OPERATOR_INVALID`.

### 12.7 `GET /api/v1/device/config`

Response 200 (`DeviceConfigResponse`), untuk Cashier `slot_count` dan `catalog_version` bernilai `null`:

```json
{
  "device_id": "CSH-001",
  "name": "Kasir Depan",
  "type": "cashier",
  "mode": "manual",
  "slot_count": null,
  "offline_enabled": true,
  "offline_txn_max": 30000,
  "offline_card_cap": 50000,
  "offline_hold_mode": "soft",
  "offline_max_window_h": 24,
  "offline_queue_max": 500,
  "catalog_version": null,
  "server_time_utc": "2026-12-08T10:00:00Z",
  "device_config_overrides": {}
}
```

Dipanggil saat boot setelah WiFi, dan oleh tombol Test Connection di portal. Kolom `mode`
mengikuti override perangkat jika ada. Mode dari portal disimpan sebagai `config.json` lokal.

### 12.8 `POST /api/v1/device/heartbeat`

Request (`DeviceHeartbeatRequest`, `extra=ignore`):

```json
{
  "fw_version": "0.1.0",
  "hw_mac": "24:6F:28:AA:BB:CC",
  "mode": "manual",
  "uptime": 3600,
  "rssi": -61,
  "free_heap": 120000,
  "queue_len": 2,
  "reconnect_count": 0
}
```

Response 200 (`DeviceHeartbeatResponse`): `{"ok": true, "server_time_utc": "...", "catalog_version": null, "sync_required": false}`.
Jika `sync_required` bernilai `true`, jalankan sync sekarang (Cashier menerima `false` karena tidak punya katalog).

Catatan: `mode` harus salah satu dari `manual`, `scanner`, `vending`. Field lain (`images_*`, `catalog_version`,
`image_error`, `fs_free_kb`) hanya untuk Vending.

### 12.9 `POST /api/v1/device/sync`

Dipanggil setelah online dan antrean tidak kosong. Batch maksimal 50 item. Urutan diproses berdasarkan
`offline_ts`. `txn_uuid` harus unik dalam satu batch.

Request (`SyncBatch`):

```json
{
  "batch_uuid": "batch-CSH-001-7",
  "items": [
    {
      "txn_uuid": "CSH-001-1-44-c3d4e5f6",
      "uid": "A1B2C3D4",
      "manual_amount": 4000,
      "price": 4000,
      "offline_ts": 1767830500,
      "ts_untrusted": 1767830500,
      "dispense_result": null,
      "pin_fail_events": 0
    }
  ]
}
```

Aturan untuk Cashier:
- `price` wajib lebih dari 0. Cashier mengisi `price = manual_amount`.
- `manual_amount` diisi. `slot_no` dan `product_id` dikosongkan.
- `dispense_result` selalu `null` untuk Cashier.
- `pin_fail_events` berisi jumlah PIN offline salah sejak sync terakhir.
- `txn_uuid` dan `batch_uuid` maksimal 36 karakter.

Response 200 (`SyncResponse`):

```json
{
  "batch_uuid": "batch-CSH-001-7",
  "total": 1,
  "accepted": 1,
  "rejected": 0,
  "results": [
    {"txn_uuid": "CSH-001-1-44-c3d4e5f6", "status": "ACCEPTED", "reason": null, "balance_after": 92000, "shortfall_id": null}
  ],
  "cache_version": 12,
  "member_cache_delta": []
}
```

Status per item: `ACCEPTED`, `DUPLICATE` (dianggap sukses), `REJECTED` (dengan `reason`, misalnya
`INSUFFICIENT_AT_SYNC`, `CLOCK_SKEW_OFFLINE`, `CARD_INACTIVE`).

Setelah respons:
1. Hapus item `ACCEPTED` dan `DUPLICATE` dari antrean.
2. Item `REJECTED`: spec 10.4 hanya menyebut penghapusan `ACCEPTED` dan `DUPLICATE`. Keputusan owner: `REJECTED` juga dihapus agar tidak diulang terus, dan dicatat di log serial. Server sudah mencatatnya di `shortfall_records` atau antrean bermasalah.
3. Respons server saat ini hanya mengirim `member_cache_delta`, tanpa tombstone. Setelah sync, firmware mengambil snapshot penuh `GET /api/v1/device/member-cache?since=0` agar UID yang sudah tidak aktif/terhapus ikut dibuang.
4. Reset `offline_spent_local`.
5. Simpan `last_sync_ts`.

Jika sync gagal di tengah (listrik mati), antrean tetap utuh. Item yang sudah diterima server akan
dibalas `DUPLICATE` pada sync berikutnya (idempotensi per `txn_uuid`).

### 12.10 `GET /api/v1/device/member-cache?since=<cache_version>`

- `since=0` untuk sinkronisasi penuh.
- `since` sama dengan versi server: `entries` kosong, tidak ada perubahan.
- `since` lebih besar dari versi server: 400 `VALIDATION_ERROR`. Firmware harus melakukan `since=0`.

Response 200 (`MemberCacheResponse`):

```json
{
  "cache_version": 12,
  "entries": [
    {
      "uid": "A1B2C3D4",
      "member_code": "MG-A00001",
      "name": "Member Test",
      "balance_snapshot": 92000,
      "snapshot_ts": "2026-12-08T10:02:00Z",
      "offline_allowance": 46000,
      "card_status": "ACTIVE",
      "entry_version": 12,
      "pin_verifier": "5333...4583",
      "pin_salt": "000102...0f",
      "local_fail_count": 0
    }
  ]
}
```

Aturan:
- `pin_verifier` dan `pin_salt` berupa string hex. String kosong berarti verifier tidak tersedia dan entri tidak boleh dipakai untuk PIN offline (rule 3).
- `local_fail_count` mencerminkan `card.pin_fail_count` di server; nilainya tidak selalu 0. Jika credential sama, `MemberCache::upsert` mempertahankan nilai maksimum antara hitungan lokal dan server.
- Implementasi server saat ini tidak mengirim tombstone dan hanya mengembalikan kartu aktif. Firmware meminta `since=0` untuk snapshot penuh, lalu menghapus UID lokal yang tidak muncul dalam snapshot.
- Maksimal 100 entri (`kCapacity`).
- Simpan `cache/members.bin` atomically (tulis `.tmp`, lalu rename). Simpan versi bersama entri (`V|version`) (spec 10.1, dan keputusan di ASSUMPTIONS).

Pemanggilan: saat boot, tiap 5 menit (spec 10.1), dan saat WS `cache.invalidate` atau `cache.update` masuk.

## 13. WebSocket `/ws/device`

### 13.1 Envelope

Semua pesan memakai envelope yang sama:

```json
{"v": 1, "id": "7f0c...uuid", "type": "bind.start", "ts": 1767830400, "data": {}}
```

- `id` adalah UUID untuk setiap pesan.
- Pesan dari server yang membutuhkan respons (`bind.*`, `cache.*`, `card.*`, `catalog.changed`, `config.changed`)
  harus dibalas `ack` dengan `data.id` = `id` pesan tersebut, dalam 5 detik (`BIND_ACK_TIMEOUT_S`, default 5).

### 13.2 Urutan koneksi

1. Buka `wss://` atau `ws://` ke `server_url` dengan path `/ws/device`.
2. Kirim `hello` dalam 10 detik, atau server menutup dengan kode 4002 `hello_required`.
3. Server membalas `hello_ok` atau menutup dengan 4003 `unauthorized` (token salah, perangkat tidak aktif, atau hardware MAC tidak cocok).
4. Setiap 10 detik kirim `ping`. Server membalas `pong`. Jika tidak ada `pong` dalam 25 detik, putuskan dan sambung ulang.
5. Server menutup dengan 4005 `idle` jika tidak ada pesan dalam 30 detik.
6. Hanya satu koneksi per perangkat. Koneksi baru mengusir koneksi lama.

### 13.3 Device ke server

| Tipe | `data` | Keterangan |
|---|---|---|
| `hello` | `{"device_id": "CSH-001", "token": "<device_token>", "fw_version": "0.1.0", "mode": "manual", "hw_mac": "24:6F:28:AA:BB:CC"}` | Pertama dan wajib. `mode` hanya dipakai server untuk Cashier |
| `ping` | `{}` | Tiap 10 detik |
| `status` | `{"state": "idle"}` atau `{"state": "busy"}` | Saat masuk dan keluar transaksi |
| `bind.card_scanned` | `{"session_uuid": "...", "uid": "A1B2C3D4", "ts": 1767830400}` | `ts` boleh epoch detik atau string ISO |
| `bind.pin_submitted` | `{"session_uuid": "...", "pin": "4610", "confirm": "4610"}` | Hanya setelah PIN baru dikonfirmasi cocok |
| `bind.cancel` | `{"session_uuid": "...", "reason": "cancelled"}` | Tombol D saat binding |
| `ack` | `{"id": "<id pesan server>"}` | Balasan untuk setiap pesan server yang butuh ack |

### 13.4 Server ke device

| Tipe | `data` | Tindakan firmware |
|---|---|---|
| `hello_ok` | `{"device_id", "server_time_utc", "ping_interval_s": 10, "pong_timeout_s": 25, "idle_disconnect_s": 30}` | Set `ws_connected`, sinkronkan jam, mulai ping |
| `pong` | `{"server_time_utc": "..."}` | Catat waktu terakhir |
| `bind.start` | `{"session_uuid", "member_name", "mode": "NEW_CARD\|REPLACE_CARD\|PIN_ONLY", "timeout_s"}` | Ack. Masuk `BIND_*`, tampil `Silahkan tempelkan kartu` dengan nama member. Jika sedang sibuk, balas `bind.error` `DEVICE_BUSY` |
| `bind.error` | `{"session_uuid", "code", "message"}` | Ack. Tampilkan `message` (misalnya `Kartu sudah terdaftar`) |
| `bind.done` | `{"session_uuid", "uid_masked": "••••C3D4", "status": "ACTIVE"}` | Ack. Tampil sukses, kembali ke MAIN |
| `bind.cancel` | `{"session_uuid", "reason"}` | Ack. Batalkan binding (termasuk saat expired) |
| `catalog.changed` | `{"version": 5}` | Tidak dipakai Cashier. Ack saja |
| `cache.invalidate` | `{"uid_list": ["..."]}` atau `{"all": true}` | Ack. Jadwalkan `member-cache` sync |
| `cache.update` | `{"uid", "balance_snapshot", "offline_allowance", "card_status"}` | Ack. Perbarui entri lokal |
| `card.status_changed` | `{"uid", "status"}` | Ack. Perbarui `card_status` lokal |
| `config.changed` | `{"keys": ["offline_txn_max", ...]}` | Ack. Panggil `GET /device/config` |
| `force_disconnect` | `{"reason": "..."}` | Tutup WS. Keputusan owner: tampil pesan, dan jangan sambung ulang sampai boot berikutnya. Belum ada di spec, dicatat sebagai keputusan v1.5. |

Pesan yang tidak dikenal diabaikan dengan log, bukan error.

### 13.5 Alur binding (spec 7.2)

1. `bind.start` masuk. Tampil `Silahkan tempelkan kartu` dan nama member di baris atas.
2. Kartu dibaca. Kirim `bind.card_scanned`.
3. Tampil `Buat PIN 4 digit`, lalu `Ulangi PIN`.
4. PIN tidak cocok: ulangi sampai 3 kali, lalu sesi gagal.
5. PIN cocok: kirim `bind.pin_submitted` dengan `pin` dan `confirm`.
6. Server membalas `bind.done` atau `bind.error`.
7. `D` kapan saja: kirim `bind.cancel`.

Mode scanner: `bind.start` diterima saat state `MAIN` dan tidak ada transaksi. Pay dan Top-up dinonaktifkan.

## 14. Selisih dan keputusan

| # | Temuan | Status | Keterangan |
|---|---|---|---|
| 1 | `txn_uuid` di sync maksimal 36, di request online sebelumnya 64 | Disetujui owner | Server sekarang memakai 36 di semua request device |
| 2 | `topup_min` dan `topup_max` tidak ada di `/device/config` | Keputusan owner: dihapus; implementasi server belum mengikuti | `server/app/services/topup.py` masih membaca setting `topup_min`/`topup_max` dengan default Rp5.000/Rp1.000.000. Firmware tidak menebak nilai dinamis; server tetap menjadi validator akhir.
| 3 | Jam: pay online, balance-check, dan top-up menolak selisih lebih dari 300 detik | Belum diputuskan | Usulan: sinkronkan jam dari `server_time_utc` di `hello_ok` atau `/device/config` bila NTP belum berhasil |
| 4 | Mode binding di server `NEW_CARD`, `REPLACE_CARD`, `PIN_ONLY`. Spec menulis label Indonesia | Tidak perlu keputusan | Firmware memakai nilai enum server dan memetakan ke teks layar |
| 5 | Penghapusan item `REJECTED` dari antrean | Disetujui owner | Item `REJECTED` dihapus dari antrean dan dicatat di log serial |
| 6 | `force_disconnect` belum punya perilaku di spec | Disetujui owner | Perilaku di bagian 13.4 |
| 7 | Schema cache server tidak menyediakan `removed`; verifier kosong dikirim sebagai string kosong; `local_fail_count` berasal dari `card.pin_fail_count` | Mengikuti implementasi server | Firmware memakai snapshot penuh `since=0` pada setiap refresh, menghapus UID lokal yang tidak ada, dan mempertahankan maksimum local/server PIN failure count. `SyncResponse` mengirim `member_cache_delta` tanpa `member_cache_removed`. |
| 8 | Batas nominal top-up pada kode server berbeda dari keputusan owner | Belum diselaraskan | Server saat ini menolak nominal di bawah Rp5.000 atau di atas Rp1.000.000 (default, dapat diubah lewat setting), walaupun keputusan owner menyatakan hanya kelipatan Rp1.000 tanpa batas atas. Firmware memvalidasi kelipatan Rp1.000 dan menampilkan error server untuk batas tambahan tersebut. |

## 15. Build, uji, dan penerimaan

### 15.1 Uji host (wajib lulus sebelum flash)

```bash
make -C firmware-common/test/native test
make -C firmware-cashier/test/native test
```

Saat ini: `firmware-common` 243 pemeriksaan, `firmware-cashier` 46 pemeriksaan, keduanya lulus
dengan ASan dan UBSan. Modul baru di bagian 10.2 harus menambah tes di folder yang sama.

### 15.2 Kriteria penerimaan Cashier (spec 16, bagian firmware)

- Build `pio run` tanpa warning kritis. Tidak ada nomor GPIO di luar `pins_cashier.h` (16.12).
- Logika murni teruji di `pio test -e native`: state machine, parser protokol, antrean, verifier PIN,
  aturan offline 10.2, tangga reconnect 11.2, pola LED 11.1 (16.13).
- Simulator `device_simulator.py` (16.14): bayar online, offline lalu sync, shortfall, binding lewat WS,
  putus lalu sambung ulang WS.
- README: cara build, flash, provisioning, tabel kabel, dan cara memulihkan Setup Code yang hilang (16.15).
- Local Setup Portal: logika Setup Code, lockout 3x dan 5x, masuk ulang lewat `D`+`*` diuji di host (16.16).

### 15.3 Urutan kerja yang disarankan

1. `net_manager`, `status_led`, `keypad_fsm`, `ws_protocol`, `txn_id`, `clock`, dengan tes host.
2. `provisioning` (logika murni) dengan tes host.
3. `device_state` (mesin layar bagian 5) dengan tes host.
4. Adaptor: NVS, LittleFS, HTTP, WS, OLED, RC522, keypad, LED.
5. `main.cpp`: menghubungkan semua modul.
6. `setup_portal` dan Test Connection.
7. Simulator dan uji di perangkat sungguhan.

Catatan: spec tidak mewajibkan urutan di atas. Urutan ini mengikuti prinsip bahwa logika bisa diuji di
host sebelum hardware tersedia, sesuai keputusan owner untuk saat ini.

## 16. Referensi kode

| Kode | Fungsi |
|---|---|
| `server/app/routers/payments.py` | `/payments`, `/balance-check`, `/transactions/{txn_uuid}` |
| `server/app/routers/topups.py` | `/topups` |
| `server/app/routers/device.py` | `/device/config`, `/device/heartbeat` |
| `server/app/routers/sync.py` | `/device/sync`, `/device/member-cache` |
| `server/app/schemas/payment.py`, `topup.py`, `device.py`, `device_heartbeat.py`, `sync.py` | Kontrak request dan response |
| `server/app/ws/handlers.py` | Urutan hello, ping, status, bind, ack |
| `server/app/ws/protocol.py` | Envelope dan daftar tipe pesan |
| `server/app/ws/commands.py` | Pesan `bind.*` dari server |
| `server/app/errors.py` | Kode error dan pesan Indonesia |
| `server/app/security/device_auth.py` | Header `Authorization` dan `X-Device-Id` |
| `firmware-cashier/core/cashier_pay.{h,cpp}` | Alur bayar dan offline yang sudah diuji |
