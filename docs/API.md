# Dokumentasi API

Kontrak cashier P6 berada di bawah prefix `/api/v1`. Nominal adalah integer Rupiah.
Ketiga endpoint memerlukan `Authorization: Bearer <device_token>` dan
`X-Device-Id: CSH-001`. Timestamp request berupa Unix epoch seconds dengan toleransi
±300 detik; timestamp response berupa ISO 8601 UTC.

## POST /api/v1/payments

> Hanya perangkat bertipe `cashier` (v1.6). Perangkat `vending` menerima 403 dan tidak ada perubahan saldo atau ledger.

Memproses debit ledger online secara atomik. PIN salah menambah counter kartu; percobaan
ketiga mengunci kartu. Debit, row transaksi, reset counter, dan refresh offline allowance
berada dalam transaksi yang sama.

Request:

```json
{
  "txn_uuid": "cashier-transaction-0001",
  "uid": "A1B2C3D4",
  "amount": 5000,
  "ts": 1793966400,
  "pin": "4610"
}
```

`txn_uuid` 1–36 karakter; UID uppercase hex 8/14/20 karakter (4/7/10 byte);
amount integer positif; PIN tepat empat digit.

Response 200:

```json
{
  "txn_uuid": "cashier-transaction-0001",
  "member_code": "MG-A00001",
  "full_name": "Member Example",
  "amount": 5000,
  "balance_before": 20000,
  "balance_after": 15000,
  "status": "COMPLETED",
  "occurred_at_utc": "2026-11-06T03:00:00Z"
}
```

UUID dan payload bisnis identik mengembalikan row asli (200) tanpa debit kedua. UUID
sama dengan payload berbeda menghasilkan 409.

## POST /api/v1/balance-check

Memverifikasi kartu/PIN dan mengembalikan saldo tanpa membuat ledger row. Keberhasilan
membuat satu audit log `balance_check`. PIN failure menggunakan counter lockout yang
sama dengan payment.

Request:

```json
{"uid":"A1B2C3D4","pin":"4610","ts":1793966400}
```

Response 200:

```json
{
  "member_code": "MG-A00001",
  "full_name": "Member Example",
  "balance": 20000,
  "as_of_utc": "2026-11-06T03:00:00Z"
}
```

## GET /api/v1/transactions/{txn_uuid}

Mengambil status transaksi milik device pemanggil.

```http
GET /api/v1/transactions/cashier-transaction-0001
```

Response 200:

```json
{
  "txn_uuid": "cashier-transaction-0001",
  "type": "PAYMENT",
  "direction": "DEBIT",
  "amount": 5000,
  "status": "COMPLETED",
  "balance_before": 20000,
  "balance_after": 15000,
  "occurred_at_utc": "2026-11-06T03:00:00Z",
  "reject_reason": null
}
```

Transaksi hilang dan transaksi milik device lain sama-sama menghasilkan 404 dan pesan
`Transaksi tidak ditemukan`, sehingga keberadaan transaksi tidak bocor.

## Error envelope dan status

Semua error memakai bentuk
`{"error":{"code":"INVALID_PIN","message":"PIN salah. Sisa percobaan: 2","details":{"attempts_left":2}}}`.

| HTTP | Code | Pesan Indonesia |
|---:|---|---|
| 200 | sukses / duplicate identik | — |
| 400 | CLOCK_SKEW | Jam perangkat tidak sinkron. Hubungi admin. |
| 400 | VALIDATION_ERROR | Permintaan tidak valid / detail validasi |
| 401 | DEVICE_REVOKED | Unauthorized device |
| 404 | VALIDATION_ERROR | Transaksi tidak ditemukan |
| 409 | DUPLICATE_TXN | Transaksi duplikat |
| 409 | TOPUP_UUID_VOIDED | UUID top-up ini sudah dibatalkan admin. Tidak ada saldo yang bertambah. Jangan diulang dengan UUID yang sama. |
| 422 | INSUFFICIENT_BALANCE | Saldo tidak cukup |
| 422 | INVALID_PIN | PIN salah. Sisa percobaan: {attempts_left} |
| 422 | CARD_LOCKED | Kartu terkunci. Hubungi admin |
| 422 | CARD_INACTIVE | Kartu tidak aktif |
| 422 | CARD_UNKNOWN | Kartu tidak terdaftar |
| 422 | MEMBER_SUSPENDED | Member nonaktif |

Autentikasi memakai pesan generik `DEVICE_REVOKED`. Endpoint P5
`GET /api/v1/device/config` tetap tersedia.


## POST /api/v1/topups

Cashier-only member top-up. Memerlukan device bearer auth dan header `X-Device-Id`.
Request berisi `txn_uuid`, UID kartu uppercase HEX, nominal integer Rupiah, nomor dan PIN operator 6 digit, PIN member 4 digit, serta `ts` Unix seconds.
Nominal harus bilangan bulat positif dan kelipatan Rp1.000. Tidak ada batas minimum atau maksimum. Operator wajib aktif, tidak terkunci, dan terikat ke Cashier tersebut. UUID identik mengembalikan hasil awal; payload berbeda menghasilkan 409.

Jika admin sudah mereset UUID tersebut (lihat "Reset top-up terkunci"), POST dengan UUID itu ditolak dengan `409 TOPUP_UUID_VOIDED` dan saldo tidak berubah. Penolakan ini berlaku juga untuk POST yang terlambat sampai setelah reset.

## Reset top-up terkunci (admin)

Dipakai saat Cashier menampilkan "TOP-UP BELUM PASTI" dan admin sudah memeriksa ledger bahwa transaksi dengan UUID itu tidak ada.

`POST /admin/cashiers/{device_pk}/topup-reset` (form, admin login dan CSRF):

| Field | Keterangan |
|---|---|
| txn_uuid | UUID yang tertahan di layar Cashier, 1 sampai 36 karakter |
| csrf_token | token CSRF admin |

Aturan server:
- UUID yang sudah ada di tabel transaksi atau top-up ditolak (409). Transaksi sudah tercatat, tidak boleh direset.
- Reset untuk UUID dan perangkat yang sama bersifat idempoten.
- UUID yang sudah direset untuk perangkat lain ditolak (409).
- Setiap reset dicatat di audit log (`TOPUP_RESET_REQUESTED`).

Setelah reset tercatat, server mengirim `topup.reset` ke Cashier (lihat WS_PROTOCOL.md). Status tetap `PENDING_DELIVERY` sampai Cashier mengirim ack. Kalau Cashier offline, reset dikirim ulang setiap Cashier terhubung. Respons: redirect ke halaman detail Cashier dengan pesan status.

Tombol dan form reset ada di halaman detail Cashier (`/admin/cashiers/{id}`), bagian "Reset top-up terkunci". Form itu memanggil endpoint di atas.


## Device WebSocket

The device transport is a WebSocket endpoint, not REST: connect to `/ws/device` and follow [WS_PROTOCOL.md](WS_PROTOCOL.md). The device token is sent in the first `hello.data.token` field, never in the URL. Existing REST endpoints are unchanged.


## Remote card binding

P11 provides the binding state machine and device WebSocket messages only. It does not add an admin REST route or WebUI. The future `POST /admin/bind-sessions` endpoint is reserved for P14.


## POST /api/v1/device/sync

Device-authenticated offline transaction synchronization. The request contains a
unique `batch_uuid` and at most 50 items. Items are processed sequentially in
ascending `offline_ts` order, regardless of their order in the submitted array.

```json
{
  "batch_uuid": "batch-2026-11-08-001",
  "items": [{
    "txn_uuid": "offline-payment-0001",
    "uid": "A1B2C3D4",
    "slot_no": null,
    "product_id": null,
    "manual_amount": null,
    "price": 5000,
    "offline_ts": 1794099600,
    "ts_untrusted": null,
    "dispense_result": null,
    "pin_fail_events": 0
  }]
}
```

Each result is `ACCEPTED`, `DUPLICATE`, or `REJECTED`. Rejected known-member
items are recorded as `transactions.status=REJECTED` without changing balance.
An insufficient-at-sync result additionally creates an OPEN
`shortfall_records` row. Unknown-card and UUID-conflict rejections are recorded
in the batch detail log only because a transaction row cannot safely be linked
to a member or would violate the unique transaction UUID constraint.

The same `batch_uuid` from the same device returns the stored result as
`DUPLICATE` without replaying writes. Repeating an item UUID with identical
business payload returns the original balance; a changed payload returns
`DUPLICATE_TXN_CONFLICT`. Item-level rejections do not fail the batch.

Response tambahan: `member_cache_delta` memuat entri cache untuk member yang disentuh batch. `member_cache_removed` memuat tombstone `{uid, entry_version}` untuk setiap kartu member tersebut yang tidak ikut di `member_cache_delta`. Contohnya kartu yang member-nya disuspend, kartunya dikunci, atau diganti. Perangkat harus menghapus UID itu dari cache lokal. Menghapus UID yang tidak ada di cache adalah no-op. Respons untuk `DUPLICATE` batch selalu memakai `member_cache_delta` dan `member_cache_removed` kosong.

## GET /api/v1/device/member-cache?since={version}

Returns changed member-cache entries for the authenticated device, limited to
the top 100 members selected by the offline cache policy. A matching version
returns HTTP 200 with an empty `entries` array; a future version returns HTTP
400 `VALIDATION_ERROR`.

`removed` lists `{uid, entry_version}` tombstones. The device must delete each UID from its
local cache. This covers cards that left the cache (suspended member, replaced, inactive or
locked card) and members that dropped out of the top-100 selection. A full snapshot
(`since=0`) always returns an empty `removed` list.

```json
{
  "cache_version": 12,
  "entries": [{
    "uid": "A1B2C3D4",
    "member_code": "MG-A00001",
    "name": "Member Example",
    "balance_snapshot": 15000,
    "snapshot_ts": "2026-11-08T02:00:00Z",
    "offline_allowance": 10000,
    "card_status": "ACTIVE",
    "entry_version": 12,
    "pin_verifier": "<hex PBKDF2 verifier, or null>",
    "pin_salt": "<hex salt, or null>",
    "local_fail_count": 0
  }]
}
```

`pin_verifier` dan `pin_salt` (spec 10.1) dipakai perangkat untuk verifikasi PIN offline. Keduanya `null` jika kartu belum punya verifier, dan perangkat wajib menolak pembayaran offline untuk kartu itu. `local_fail_count` selalu `0` dari server. Perangkat menyimpan hitungannya sendiri, dan hitungan itu tidak direset oleh delta berikutnya kecuali verifier PIN berubah.

Both endpoints require `Authorization: Bearer <device_token>` and
`X-Device-Id`. Batch size over 50 returns HTTP 400 `VALIDATION_ERROR`.

## POST /api/v1/device/heartbeat

Dipanggil perangkat secara berkala (Cashier dan Vending). Autentikasi: `Authorization: Bearer <token>` dan `X-Device-Id`.

Body (field tidak dikenal diabaikan):

| Field | Tipe | Keterangan |
|---|---|---|
| `fw_version` | string (wajib) | Versi firmware, maks 32 karakter |
| `hw_mac` | string, opsional | Format `AA:BB:CC:DD:EE:FF`; informasional |
| `mode` | `manual` \| `scanner` \| `vending`, opsional | Mode yang dilaporkan perangkat |
| `uptime` | integer ≥ 0 (wajib) | Detik sejak boot |
| `rssi` | integer -127..0, opsional | Kekuatan sinyal WiFi |
| `free_heap` | integer ≥ 0 (wajib) | Byte heap bebas |
| `queue_len` | integer ≥ 0 | Jumlah antrean `pending.log` |
| `reconnect_count` | integer ≥ 0 | Jumlah reconnect sejak boot |
| `catalog_version` | integer ≥ 0, opsional | Versi katalog yang diterapkan perangkat (Vending) |
| `images_ok`, `images_total` | integer ≥ 0, opsional | Status gambar produk |
| `image_error` | string ≤ 200, opsional | Error unduh gambar terakhir |
| `fs_free_kb` | integer ≥ 0, opsional | Ruang LittleFS bebas (KB) |

Response 200:

```json
{ "ok": true, "server_time_utc": "2026-11-30T06:00:00Z", "catalog_version": 7, "sync_required": false }
```

- `sync_required` bernilai `true` untuk Vending jika `catalog_version` perangkat berbeda dari versi server. Cashier selalu `false` dan `catalog_version` bernilai `null`.
- Payload terakhir disimpan di `devices.last_heartbeat_json` dengan `received_at_utc`. `fw_version` diperbarui. Presence (`last_seen_at`) diperbarui oleh autentikasi perangkat.
- Validasi gagal: 400 dengan envelope error standar.

## Vending (spec §9.4, §9.5, §12)

Semua endpoint memakai Bearer device token + `X-Device-Id`. Hanya perangkat bertipe `vending`; Cashier menerima 403.

- `GET /api/v1/vending/catalog?since=<version>`: mengembalikan `{version, slot_count, slots[]}`. Setiap slot 1..`slot_count` selalu ada; slot kosong memiliki `product_id: null` dan `is_active: false`. Setiap slot juga memiliki `product_active` (produk aktif) dan `stock_available` (`stock - reserved_stock`, minimum 0). `is_active` tetap dikirim untuk kompatibilitas. Balasan `304` bila `since` sama dengan versi katalog. `image_url` memakai `/api/v1/media/products/<file>`.
- `POST /api/v1/vending/payments`: body `{txn_uuid, uid, slot_no (1-16), ts, pin}`. Harga dibaca server dari produk, tidak dari perangkat. Saldo didebit satu kali dan transaksi berstatus `PENDING_DISPENSE`. Stok belum berkurang. Error: `INVALID_PIN`, `CARD_LOCKED`, `INSUFFICIENT_BALANCE`, `OUT_OF_STOCK`, `PRODUCT_INACTIVE`, `OFFLINE_LIMIT`, `DUPLICATE_TXN` (ID sama dengan payload berbeda).
- `POST /api/v1/vending/payments/{txn_uuid}/dispense-result`: body `{result: "ok" | "failed"}`.
  - `ok`: status menjadi `COMPLETED` dan stok slot berkurang satu. Dapat diulang dengan aman.
  - `failed`: status `DISPENSE_FAILED` dan refund penuh otomatis (baris `REFUND`). Dapat diulang dengan aman.
  - Transaksi milik perangkat lain: 404.
- `GET /api/v1/media/products/{file}`: JPEG produk. Nama file dibatasi regex, path traversal ditolak (404). Cache `immutable` satu tahun karena nama file memuat hash.
