# firmware-cashier

Status: alur bayar mode manual (spec 6.5 dan 6.6) sudah ditulis sebagai logika murni dan diuji di host. Layar, NFC, keypad, WiFi, dan HTTP ESP32 belum ada.

## Isi

- `core/cashier_pay.{h,cpp}`: alur bayar. Pengiriman ulang dengan `txn_uuid` yang sama maksimal 3 kali dalam 15 detik. Jika tidak ada balasan, status diperiksa lewat `GET /api/v1/transactions/{txn_uuid}`. Jika status tidak diketahui, alur offline dicoba. Kalau tidak memenuhi syarat, layar menampilkan `STATUS TIDAK PASTI, hubungi admin` beserta `txn_uuid`.
- `include/pins_cashier.h` (di `firmware-cashier/include/`): pin ESP32-WROOM-32 dari spec 6.1.
- `test/native/`: tes host. Menggunakan sumber `firmware-common`.

## Antarmuka yang harus diisi adaptor ESP32

- `ServerLink`: `postPayment` untuk `POST /api/v1/payments`, dan `getTransaction` untuk `GET /api/v1/transactions/{txn_uuid}`. Adaptor memetakan respons menjadi `ServerReply`.
- `Clock`: waktu milidetik untuk jendela 15 detik, dan epoch detik untuk aturan offline. Mengembalikan 0 jika jam belum valid.
- `PinVerifier`: PBKDF2-HMAC-SHA256 20.000 iterasi dari `firmware-common/src/mgroup_pin_verifier.cpp`; implementasi yang sama diuji di host dan dipakai firmware ESP32. Hanya dipakai saat offline.

## Menjalankan tes

```bash
make -C firmware-cashier/test/native test
```

Tes belum berjalan terhadap server sungguhan. Itu langkah berikutnya.
