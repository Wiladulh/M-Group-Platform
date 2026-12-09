# M-Group Cashier Firmware

`firmware/cashier/` adalah adapter perangkat ESP32. Logika transaksi tidak disalin ke direktori ini: translation-unit wrapper mengompilasi langsung sumber dari `firmware-cashier/core/` dan `firmware-common/src/`. Dengan demikian, binary ESP32 memakai implementasi yang sama dengan native test.

## Source of truth

- Kontrak dan alur perangkat: `firmware-cashier/SPEC_CASHIER.md`
- Logika pembayaran dan retry/idempotensi: `firmware-cashier/core/cashier_pay.cpp`
- Peta GPIO: `firmware-cashier/include/pins_cashier.h`
- Cache member, kebijakan offline, antrean, CRC, dan PBKDF2: `firmware-common/`
- Adaptor ESP32: `src/cashier_api.cpp`, `src/cashier_websocket.cpp`, penyimpanan LittleFS, dan `src/main.cpp`

Wrapper sumber bersama:
- `src/shared_cashier_pay.cpp`
- `src/shared_mgroup_member_cache.cpp`
- `src/shared_mgroup_offline_policy.cpp`
- `src/shared_mgroup_pending_queue.cpp`
- `src/shared_mgroup_pin_verifier.cpp`
- `src/shared_mgroup_util.cpp`

Jangan membuat salinan implementasi logika transaksi di `firmware/cashier/`. Jika aturan transaksi berubah, ubah sumber referensi dan tes host terlebih dahulu.

## API server

Adapter memakai kontrak yang didefinisikan di `firmware-cashier/SPEC_CASHIER.md` dan server:
- `POST /api/v1/payments`
- `GET /api/v1/transactions/{txn_uuid}`
- `POST /api/v1/balance-check`
- `POST /api/v1/topups`
- `GET /api/v1/device/config`
- `POST /api/v1/device/heartbeat`
- `POST /api/v1/device/sync`
- `GET /api/v1/device/member-cache?since=0` (snapshot penuh; endpoint server saat ini tidak menyediakan tombstone)
- WebSocket `/ws/device`

Semua REST request memakai `Authorization: Bearer <device_token>` dan `X-Device-Id`. HTTPS memerlukan Root CA yang valid; tidak ada TLS insecure fallback. Top-up operator hanya boleh dikirim melalui HTTPS.

## Partisi flash ESP32 4 MB

`cashier_4mb_ota.csv` menyediakan dua slot OTA masing-masing 1.5625 MiB, LittleFS 768 KiB, NVS, dan coredump. Firmware hasil build saat ini sekitar 1.45 MB, sehingga masih memiliki ruang pengembangan sekitar 185 KiB per slot. Layout ini mensyaratkan flash 4 MB.

Perubahan dari partition table default memindahkan awal LittleFS. Data antrean/cache pada layout lama tidak dimigrasikan. Pada NVS yang benar-benar baru, firmware boleh memformat LittleFS saat mount pertama gagal. Jika NVS lama masih berisi konfigurasi, firmware tidak memformat otomatis dan menonaktifkan storage agar antrean tidak terhapus diam-diam. Sebelum migrasi perangkat lama, sinkronkan/backup antrean lalu lakukan full flash erase; provisioning perlu diulang. Partisi NVS tetap di offset dan ukuran yang sama.

## Build dan tes

Dari root repository:

```bash
make -C firmware-common/test/native test
make -C firmware-cashier/test/native test
pio run -d firmware/cashier -e cashier
```

CI menjalankan kedua native test sebelum build ESP32. Dependency PlatformIO dipulihkan melalui `Wiladulh/github-actions-library/actions/platformio@v1`; cache hanya optimasi dependency, bukan syarat build.

## Status dan batas keselamatan

- Pembayaran online, cek saldo, top-up online, dan alur WebSocket binding tersedia di adapter.
- Cache member terenkripsi menggunakan AES-256-GCM melalui PSA Crypto; PBKDF2 memakai implementasi bersama yang diuji host. Kunci AES saat ini disimpan di Preferences/NVS; tanpa ESP32 Flash Encryption/NVS Encryption, dump fisik seluruh flash tetap dapat mengungkap kunci dan cache. Enkripsi file ini bukan perlindungan terhadap ekstraksi fisik penuh.
- Antrean offline disimpan persisten dengan dua snapshot dan CRC. Sync batch maksimum 50 item; hasil `ACCEPTED`, `DUPLICATE`, dan `REJECTED` ditangani sesuai kontrak server.
- Pembayaran offline tetap dinonaktifkan sampai rekonsiliasi `pin_fail_events` tervalidasi end-to-end. Jangan mengaktifkannya hanya karena cache dan queue sudah tersedia.
- Top-up dengan status jaringan tidak pasti mempertahankan `pending_topup_uuid`. Respons status `NotFound` tidak menghapus pengunci karena POST awal mungkin masih diproses. Operator tidak boleh mengulangi top-up; admin harus memeriksa transaksi di server dan memastikan statusnya sebelum melakukan pemulihan perangkat.
- Pembayaran dan top-up menolak UUID transaksi kosong atau lebih dari 36 karakter sebelum mengirim request. Build ESP32 pada commit audit telah lulus, sehingga dugaan ambiguitas `String(int64_t)` tidak memerlukan perubahan kode.
- Build CI bukan pengganti pengujian fisik keypad, RC522, OLED, Wi-Fi, TLS, dan pemulihan listrik mati.

GPIO berada hanya di `firmware-cashier/include/pins_cashier.h`. GPIO0 dan GPIO4 sensitif terhadap kondisi boot; jangan menekan keypad saat reset.