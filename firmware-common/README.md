# firmware-common

Logika offline bersama untuk firmware Cashier dan Vending (spec §6.6, §10). Modul ini tidak bergantung pada Arduino atau ESP-IDF, sehingga bisa diuji di host.

## Isi

| Modul | Spec | Fungsi |
|---|---|---|
| `mgroup_offline_policy` | 10.2 | Tujuh aturan pembayaran offline, berurutan. Hasil pertama yang gagal menentukan pesan. |
| `mgroup_member_cache` | 10.1 | Cache maksimal 100 member, invalidasi, dan kunci PIN lokal setelah 3 kegagalan. |
| `mgroup_pending_queue` | 10.3 | Antrean transaksi dengan baris `payload|crc32`. Baris rusak dilewati dan dihitung. |
| `mgroup_util` | 10.3, 2 | MAC kanonik, `txn_uuid`, CRC-32, hex. |

## Yang belum ada di modul ini

- Verifikasi PIN PBKDF2-HMAC-SHA256 (20.000 iterasi). Butuh mbedTLS di ESP32. Di sini PIN hanya diwakili oleh flag `pinOk` dari pemanggil.
- Penulisan file dan fsync ke `/queue/pending.log`. Di sini hanya ada `serialize` dan `load`.
- Koneksi WiFi, WebSocket, dan HTTP.
- Sinkronisasi batch dan pemrosesan balasan `ACCEPTED`, `DUPLICATE`, `REJECTED`.

## Menjalankan tes

```bash
make -C firmware-common/test/native test
```

Tes memakai g++ dengan `-Werror`. Build ESP32 belum dicoba.
