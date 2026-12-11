# Asumsi Implementasi

> Every time the spec is ambiguous, choose the simplest safe option, record it here, and continue. Do not stop to ask.

## Catatan asumsi
- Setiap keputusan tambahan dicatat di bawah fase terkait.

## P1.5
- app/config.py sudah memiliki default untuk seluruh setting yang digunakan; .env.test tidak diperlukan.
- Menambahkan python-dotenv karena Pydantic Settings membaca env_file=".env".
- Ruff import grouping diperbaiki secara minimal; logika tidak berubah.
- CI tidak menyimpan DATA_KEY produksi; key pengujian dibuat acak per proses.
- Root .gitignore dibuat; server/.gitignore dipertahankan.

## P2
- Enum/status disimpan sebagai String dengan CHECK constraints agar validasi ditegakkan SQLite.
- JSON payload disimpan sebagai TEXT; encoding/decoding menjadi tanggung jawab lapisan aplikasi.
- DateTime(timezone=True) digunakan; SQLite tidak memiliki tipe timestamp ber-timezone native, sehingga aplikasi wajib menulis/membaca UTC.
- Kolom non-null mengikuti spesifikasi; default sederhana seperti status ACTIVE dan counter 0 dipasang bila aman.
- catalog_meta dan admin_users singleton ditegakkan dengan CHECK(id = 1).
- Migration test memakai SQLite in-memory; WAL tidak didukung in-memory, sedangkan engine aplikasi file-backed mengaktifkan WAL.
- FK memakai ON DELETE RESTRICT untuk melindungi histori transaksi/audit.

## P2.1 — DATA_KEY test isolation
- DATA_KEY wajib valid Base64 yang mendekode tepat 32 byte; pytest membuat key acak per sesi.

## P3 — Security primitives
- Argon2id memakai parameter default modern dari argon2-cffi karena spesifikasi tidak menentukan angka parameter.
- DATA_KEY dan PIN_PEPPER adalah secret independen dan tidak boleh masuk repository atau log.

## P4 — Ledger dan Allowance MVP
- SQLite concurrency test memakai file-backed database, WAL, busy_timeout 30000, dan BEGIN IMMEDIATE untuk menghindari deferred read-to-write lock upgrade.
- Engine produksi juga memakai BEGIN IMMEDIATE (`app/db.py`, `make_engine`). Tanpa ini, status member dibaca di luar kunci tulis, sehingga perubahan status yang ter-commit di antara pembacaan dan debit tidak terdeteksi (audit temuan 4). Tradeoff: setiap transaksi, termasuk GET, mengambil kunci tulis saat mulai. Pada skala perangkat ini, dampaknya kecil. Tes: `tests/test_concurrency_prod.py`.
- Tombstone respons sync (`member_cache_removed`) mencakup semua kartu member terdampak batch yang tidak ikut di delta. Batch tidak punya `since`, sehingga tidak ada filter versi. Ini aman karena menghapus UID yang tidak ada di cache adalah no-op. Full snapshot GET tidak memuat tombstone.
- Persistensi cache firmware: versi cache dan semua entri disimpan sebagai satu kumpulan baris. Versi tanpa entri tidak boleh dipulihkan, karena perangkat akan meminta `since` dan hanya menerima perubahan setelahnya. Jika satu baris gagal CRC atau tidak valid, seluruh state ditolak dan perangkat mulai dari `since=0`.
- Entri cache membawa `pin_verifier` dan `pin_salt` (spec 10.1). `local_fail_count` adalah milik perangkat. Server mengirim `0` sebagai nilai awal, dan delta berikutnya tidak mereset hitungan lokal kecuali verifier atau salt berubah. Ini menutup celah penguncian: PIN salah tiga kali tidak bisa dibuka lagi dengan menunggu delta.
- Denominator allowance MVP diproksikan sebagai jumlah device ACTIVE dengan config_json.offline_enabled=true; P9 menggantinya dengan cache membership aktual.
- N=0 menghasilkan mapping kosong; tidak ada pembagian nol atau allowance fiktif.
- Perubahan saldo menghitung ulang allowance dalam transaksi ledger yang sama.
- Reversal menambah baris ADJUSTMENT; original tidak diubah. Refund otomatis menggunakan source ADMIN karena CHECK schema membatasi source.
- REJECTED tidak memengaruhi invariant saldo.

## P5 — Device authentication, config, dan seed
- Global setting dibaca dari tabel settings dan di-cast mengikuti tipe default; nilai device.config_json menimpa nilai global. Field device_config_overrides mengembalikan dictionary override yang tersimpan, bukan seluruh effective config.
- Seed P5 menetapkan offline_enabled=true untuk ketiga device development agar allowance MVP P4 mengenali device tersebut. Nilai ini dapat diubah melalui config_json.
- Device config default offline_enabled=true untuk kedua jenis device; spesifikasi menyebut Cashier manual default true dan Vending mengikuti kemampuan offline-first. Admin dapat menonaktifkan per device melalui config_json.
- Cashier mode awal disimpan di reported_mode="manual"; override config_json.mode mengalahkan nilai tersebut. Vending mengembalikan mode=null dan slot_count.
- Device Key hanya dicetak untuk device yang baru dibuat; seed kedua kali tidak dapat menampilkan ulang key karena database hanya menyimpan hash.
- P5 tidak menambah endpoint atau token Admin. P14 wajib memastikan semua route /admin/* hanya menerima session cookie dan menolak header Authorization (Section 16 #17).
- CLOCK_SKEW disediakan sebagai domain error handler 409; pemeriksaan timestamp request akan diterapkan pada fase transaksi.
- Failed authentication does not update last_seen_at/last_ip; successful authentication schedules a presence update only after ACTIVE status and token verification.

## P3 patch — reject all-zero DATA_KEY
- Settings.data_key dan _load_fernet_key() sama-sama menolak key Base64 yang mendekode menjadi 32 byte nol; key wajib berisi setidaknya satu byte non-zero.
- Regression tests mencakup validator Settings, loader Fernet, key acak 32 byte, dan key acak per-session pytest.

## Coverage patch — measure the complete app package
- Pytest coverage scope diperluas dari `app/security` menjadi seluruh package `app` (`--cov=app`); threshold tetap 70% dan tidak ada module yang dikecualikan.
- Hasil CI scope seluruh `app` setelah P4: **89,44%** (881 statements, 93 missed), 90 tests passed. Tidak ada module di bawah 70%; terendah `app/cli.py` 72%, `app/services/settings.py` 73%, dan `app/services/ledger.py` 75%.

## P4 patch — composable ledger mutations
- `_debit_internal()` dan `_credit_internal()` hanya boleh dipanggil di dalam transaksi aktif; keduanya tidak melakukan commit/rollback. Caller bertanggung jawab membungkus seluruh perubahan ledger, allowance, dan co-write (misalnya audit/PIN reset) dalam satu `session.begin()`.
- Public `debit()` dan `credit()` tetap aman secara default dan tetap membuka satu transaksi sendiri sebelum memanggil method internal.
- `reverse()` dan metode perubahan status dispense tetap memiliki transaksi sendiri; akan direfaktor saat komposisi dibutuhkan oleh P6 vending atau P8 admin topup.

## P5 patch — isolated device-auth session
- Device authentication performs its SELECT in a dedicated `get_auth_session()`; the dependency always closes that session and never commits it.
- Authentication returns immutable `DeviceAuthInfo` data (including `name`) rather than an ORM entity; no ORM object crosses a session boundary.
- The handler's `get_session()` is transaction-neutral: it rolls back on exceptions and always closes, but never auto-commits. A handler explicitly owns its business transaction with `session.begin()`.
- Successful authentication schedules `_update_presence()`, which opens, commits/rolls back, and closes its own `SessionLocal`; failed authentication never schedules a presence update.
- SQLAlchemy autobegin starts a transaction on the first SELECT. Isolating the auth SELECT prevents that implicit transaction from occupying the handler session and allows the handler to open its own explicit transaction without `InvalidRequestError`.
- Regression coverage verifies the dataclass fields, clean handler `session.begin()`, no checked-out connection after a TestClient response, successful/failed presence behavior, and the presence task's independent session.

## P6 — Cashier payments dan balance-check

- Timestamp menggunakan Unix epoch seconds dan toleransi ±300 detik; di luar rentang menghasilkan HTTP 400 `CLOCK_SKEW`. Pesan Indonesia untuk celah Section 14.14: **"Jam perangkat tidak sinkron. Hubungi admin."**
- PIN salah pada `POST /api/v1/balance-check` menambah counter `cards.pin_fail_count` yang sama dengan pembayaran. PIN, kartu, dan risiko penyalahgunaan sama sehingga percobaan tidak dapat di-reset dengan berpindah endpoint.
- Counter PIN gagal disimpan dan di-commit dalam transaksi independen agar bertahan ketika request bisnis gagal. Percobaan ketiga mengubah kartu menjadi LOCKED dan menghasilkan `CARD_LOCKED`; PIN benar mereset counter dalam transaksi utama.
- SELECT card/member dan idempotency dilakukan sebelum transaksi penulisan. Session di-rollback untuk menutup SQLAlchemy autobegin sebelum `session.begin()`, sesuai session transaction-neutral P5.
- Idempotency membandingkan member, card, device, PAYMENT/DEBIT, ONLINE, amount, dan actor. Waktu server tidak dibandingkan karena retry identik terjadi pada waktu berbeda; response menggemakan row asli.
- Balance-check tidak menulis ledger; audit `balance_check` disimpan dalam transaksi independen dengan actor DEVICE, device id, member id, IP, serta before/after null.
- GET transaction menyamarkan transaksi hilang dan transaksi lintas device sebagai HTTP 404 dengan pesan sama.
- HTTP status P6: 200 sukses dan duplicate identik; 400 CLOCK_SKEW/VALIDATION_ERROR; 401 device auth; 404 transaksi hilang/lintas device; 409 duplicate UUID payload berbeda; 422 saldo tidak cukup, PIN salah, kartu terkunci/tidak aktif/tidak dikenal, atau member suspended.
- Logging memakai JSON formatter dan filter tanpa dependency eksternal. Filter menyamarkan PIN, Authorization/Bearer, nilai X-Device-Id, UID (hanya empat karakter terakhir), dan NIK. Secret tidak boleh dimasukkan ke pesan log.
- Adaptasi struktur: Card berada di `app.models.member` tanpa ORM relationship `member`; service mengambil Member melalui `card.member_id`. DomainError P5 tetap kompatibel dengan positional message lama sambil menambahkan code, status_code, message_format, details, dan rendered_message.


## P7 — Cashier top-up
- PIN operator menggunakan Argon2id dengan parameter default argon2-cffi yang sama dengan primitive P3; modul terpisah `security/operator_pin.py` disiapkan untuk dipakai P14.
- Lima kegagalan PIN operator mengunci operator selama 15 menit; counter kegagalan di-commit pada transaksi independen agar tidak hilang ketika transaksi top-up ditolak.
- Operator harus memiliki relasi `operator_devices` ke Cashier pemanggil. Device Vending ditolak sebelum validasi kartu.
- Migration 0002 sempat memperluas sumber ledger untuk transaksi TOPUP CASHIER; penyimpangan ini dikoreksi oleh migration 0004 agar kembali mengikuti Section 5.
- Request UUID disimpan pada `topup_requests.request_uuid` dan ledger `transactions.txn_uuid`; kedua tabel memiliki unique constraint masing-masing.

- CI final P7 (commit `370d8eedcd495fe3c899b33c1e2b3785e11dd875`): Ruff check + format SUCCESS; Pytest 132 passed; coverage seluruh package app 90,38% (1.310 statements, 126 missed). Tidak ada WebSocket atau Admin WebUI pada P7.


## P8 — Admin top-up service layer
- Top-up admin menggunakan `topup_requests.source=WEBUI` sesuai Section 5; migration 0003 sempat menambahkan ADMIN dan dikoreksi oleh migration 0004.
- `LedgerService._reverse_internal()` adalah primitive komposisional tanpa commit dan wajib dipanggil dalam transaksi aktif; public `reverse()` tetap membuka transaksi sendiri lalu mendelegasikan ke primitive tersebut.
- AdminTopupService menerima `performed_by_admin_id` dan IP dari caller; service tidak mengelola request/session WebUI, sehingga dapat dipakai kelak oleh handler P14 tanpa coupling HTTP.
- Reversal top-up hanya dilakukan jika saldo saat ini masih mencukupi seluruh nominal; jika tidak, domain mengembalikan REVERSE_INSUFFICIENT dengan pesan untuk memakai Koreksi Saldo setelah verifikasi.

- CI final P8 (commit `e2509927de86ac37762842675e7b746b55a52dd4`): Ruff check + format SUCCESS; Pytest 142 passed; total coverage 90,36%. P8 menambahkan 10 test case dibanding P7.


## P9 — Allowance cache and event hook
- Per-device cache membership is computed from completed PAYMENT rows: top 100 by count on that device in the last 60 days, ties by most recent payment, then global recent-payment fill. Eligibility requires ACTIVE member and ACTIVE card.
- N is the number of active offline-capable device caches that include the member. Each included device gets `min(offline_card_cap, floor(balance/N))`; this keeps the allowance sum bounded by the balance.
- `offline_hold_mode=soft` preserves full online spendability. `hard` reserves `sum(offline_allowances.amount)`; PaymentService and AdminTopupService.reverse_topup enforce the resulting spendable balance before debiting.
- CacheUpdateEvent is queued in `session.info["mgt_pending_events"]`; SQLAlchemy `Session.after_commit` publishes it through the in-process EventBus. `Session.after_rollback` clears the queue to prevent stale events if a session is reused. P10 may add a WS subscriber; none is included in P9.

- CI final P9 (commit `c2066b970db9317fcd97c8088da4cda5b34d41aa`): Ruff check + format SUCCESS; Pytest 151 passed; total coverage 90,69%. Regression tests P4/P6 were updated to seed the active card and completed-payment history required by the new cache eligibility predicate. `test_allowance_sum_never_exceeds_balance` passed.

## P7–P9 enum alignment
- transactions.source must remain ONLINE|OFFLINE_SYNC|ADMIN per Section 5. Cashier topup is distinguished by topup_requests.source=CASHIER, not by transactions.source. Admin/WebUI topup uses topup_requests.source=WEBUI. The ADMIN/CASHIER source additions in migrations 0002/0003 are corrected by migration 0004.
- Migration 0004 uses no persistent helper table. Downgrade is intentionally lossy: all transactions.source=ADMIN rows become CASHIER and all topup_requests.source=WEBUI rows become ADMIN, including rows that were valid before upgrade. This corrective migration is not expected to be downgraded in production; back up the database before any downgrade.


## P10 — WebSocket device transport
- Device events are emitted on authenticated connect/disconnect; an open OFFLINE row is closed on reconnect. Reconnect within 120 seconds is WIFI_RECONNECT, otherwise ONLINE.
- One active socket per device is enforced in-process; replacement closes the old socket with 4001.
- WebSocket database operations use short-lived sessions; no ORM session is held for the socket lifetime.
- Close codes: 4001 replaced; 4002 hello required/invalid; 4003 unauthorized; 4004 bind unsupported before P11; 4005 idle; 4006 heartbeat timeout.
- Alert webhook JSON is {device,event,since}; delivery is asynchronous, best-effort, and timeout-limited.
- Heartbeat timing is 10-second ping target, 25-second pong timeout, and 30-second idle disconnect. Offline alert threshold defaults to 120 seconds.
- P10 defines all protocol type literals; bind.* handlers are deferred to P11.


## P10 test execution details
- Each WebSocket integration test owns its own Starlette TestClient context; tests are not skipped or mocked at the transport boundary.
- BroadcastBus maintains an async consumer per active TestClient event loop and dispatches committed events through the most recently started active loop. This avoids cross-loop task awaits and duplicate event delivery when the session-scoped REST TestClient fixture coexists with per-test WebSocket clients.
- The offline monitor tolerates a not-yet-migrated test database by logging and retrying on SQLAlchemy errors; production startup still expects the schema migrations to have been applied.
- Cache update broadcasts are targeted per connected device so each device receives its own computed offline allowance; card status and catalog changes are broadcast to all connected devices.


## P11 — Remote card binding
- Every server binding command is tracked by envelope ID and expects an `ack` within 5 seconds. `BIND_ACK_TIMEOUT_S` may shorten this deadline in tests; acknowledgement timeout is warning-only and does not fail a committed bind.
- PIN confirmation stores a peppered HMAC candidate hash, not plaintext. PIN mismatch increments the session retry counter; the third mismatch moves the session to FAILED. Successful DONE resets the retry counter and clears the candidate hash.
- REPLACE_CARD changes old ACTIVE/LOCKED cards to REPLACED, removes the member's existing offline allowance rows, inserts the replacement, and queues cache invalidation/update events in the same database transaction.
- PIN_ONLY requires the scanned UID to belong to the target member and the card to be ACTIVE or LOCKED. Unknown UID returns CARD_UNKNOWN; another member's UID returns BIND_CONFLICT.
- Binding sessions expire after 90 seconds. The expiry worker scans every 5 seconds and sends an acknowledged bind.cancel command.
- P11 deliberately adds no admin router or WebUI; P14 owns POST /admin/bind-sessions.

- P11's NEW_CARD happy path and device-initiated cancellation are integration-tested through real `TestClient.websocket_connect` sessions. Fake sockets are limited to isolated expiry/ack command tests; the end-to-end binding transport is not mocked.
- P11 has no admin REST endpoint. P14 will add `POST /admin/bind-sessions`; P11 exposes the reusable service and WebSocket command helpers only.


## P12 — Offline synchronization and member cache

- Every sync batch is processed in one database transaction. Items are applied
  sequentially by ascending `offline_ts`; the server does not parallelize
  ledger operations.
- A known-member rejected offline item is represented by a
  `transactions.status=REJECTED` row with equal before/after balances. It is
  excluded from ledger verification because `verify-ledger` sums only
  COMPLETED, PENDING_DISPENSE, DISPENSE_FAILED, and REVERSED statuses.
- Insufficient-at-sync rejection creates both the REJECTED transaction and an
  OPEN shortfall row in the same batch transaction. The shortfall foreign key
  therefore always references a transaction row. The member balance is not
  modified.
- `transactions.member_id` is NOT NULL. CARD_UNKNOWN items cannot create a
  transaction row; the complete submitted item and its rejection result are
  retained in `pending_sync_log.detail_json`. A transaction UUID conflict
  likewise remains in detail_json and never inserts a second row.
- Batch idempotency is scoped by (device_id, batch_uuid) and uses the persisted
  `pending_sync_log.detail_json`; transaction idempotency is scoped by
  `txn_uuid` and payload comparison.
- The global member-cache version is stored in the arbitrary-key
  `settings.member_cache_version` setting. It is independent of
  `catalog_meta.version`; allowance refreshes and card-status changes bump it.
- The sync batch limit is 50. The client is responsible for enforcing the
  maximum local queue of 500 pending items; the server accepts batches only.


## P13 — Background tasks and automatic dispense refund

- `pending_dispense_monitor_loop` runs every 30 seconds. It selects transactions with `status=PENDING_DISPENSE` and `created_at` older than two minutes. A stale transaction is rechecked under the ledger transaction and atomically changed to `REFUNDED` with one linked CREDIT/REFUND row. The status transition is the idempotency guard.
- `admin_session_monitor_loop` runs every 60 seconds and sets `revoked_at` only for expired, not-yet-revoked sessions.
- Both new workers catch cycle failures, preserve cancellation, and are lifespan-managed with the existing 5-second binding-expiry and 10-second offline-monitor workers. Shutdown cancels all four and awaits them with `return_exceptions=True`.
- Added migration 0006 to extend the transaction status CHECK constraint with `REFUNDED`; existing statuses and ledger rows are preserved.
- Cache-version mutation audit: card status changes in `binding.py`, `payment.py`, `topup.py`, and `sync.py` call `bump_member_cache_version`. `ledger.py` does not mutate card status; automatic refund changes transaction/member balance and allowance snapshots only. Allowance refresh already bumps member-cache version and publishes `CacheUpdateEvent`.

## A-P13-FIX1-01: REFUNDED status superseded

- Date: 2026-11-08
- Decision: Transaction status `REFUNDED` is not valid per spec §5.
  Refunds are separate `REFUND` ledger rows (type=`REFUND`, direction=`CREDIT`);
  original payment becomes `DISPENSE_FAILED` (if dispense failed) or stays
  `COMPLETED` (if reversal was for another reason and handled via ADJUSTMENT).
- Supersedes: prior assumption that `REFUNDED` was a valid transaction status.
- See: P13-FIX1, spec §5.

## A-P14-01: Single admin, no RBAC

- Date: 2026-11-08
- Decision: WebUI has exactly ONE admin account (spec §4.1, §14.2, Decision #21).
  No roles, no staff accounts, no `operator_permissions` table.
  "Operator" is a Cashier-keypad identity (Operator Code + 6-digit PIN), not a
  WebUI user.
- Rationale: spec v1.3 mandates single admin. Earlier chat scope with
  ADMIN/OPERATOR roles and granular permissions was reverted before any code
  was written.

## A-P14-02: Setup wizard not needed

- Date: 2026-11-08
- Decision: Admin is created via `python -m app.cli seed-minimal` from env
  `ADMIN_USERNAME` / `ADMIN_PASSWORD` with `must_change_password=True`.
  No first-run `/setup` wizard. Forced password change on first login via
  `/admin/settings/password` (spec §14.5).
- See: spec §4.1, §14.5.

## A-P14-03: QRIS / Xendit deferred to post-v1.3

- Date: 2026-11-08
- Decision: QRIS manual page and Xendit integration are OUT OF SCOPE for v1.3
  (spec Decision #19: "Out of scope v1.3: QRIS/cash, OTA, multi-branch, mobile
  app, shift-register driver, automatic debt, Admin API Token").
  They will be developed AFTER the server is built, tested live, and operational,
  as a separate phase requiring spec amendment to v1.4+.
- Rationale: spec is the binding SSoT. Adding QRIS/Xendit now would violate it
  and expand scope beyond Section 14.


## P14-c — NIK dapat diubah (keputusan pemilik proyek, 2026-11-25)
- Konflik antara spec §4.4 / keputusan #35 (NIK diisi sekali, tidak dapat diubah) dan spec §14.7 (Edit boleh mengubah NIK) diselesaikan dengan: NIK boleh diubah dari halaman Edit member, untuk mengantisipasi salah input atau perubahan identitas.
- Setiap perubahan NIK wajib ditulis ke `audit_logs` dengan pesan `NIK diubah` tanpa menyimpan nilai NIK di log.
- Saat NIK diubah, `nik_idx` (blind index) dihitung ulang dan tetap wajib unik (`VALIDATION_ERROR` jika sudah dipakai member lain).

## P14-d — Detail dan edit member
- Status member di database tetap `ACTIVE|SUSPENDED` sesuai schema. Label UI "Aktif" dan "Nonaktif" memetakan ke nilai tersebut.
- Alasan perubahan status disimpan di kolom `after_json` audit log, karena tabel `members` tidak punya kolom alasan.
- Riwayat saldo di halaman detail dibatasi 50 baris terakhir sebagai langkah sederhana; paginasi penuh ditunda.
- Suspend memakai bump versi cache (`bump_member_cache_version`) sebagai mekanisme dorong ke unit. Push WS `cache.invalidate` belum diimplementasikan di fase ini.

## Reset admin password (CLI)
- Perintah `python -m app.cli reset-admin-password` meminta password baru dua kali di konsol. Aturan password memakai `validate_admin_password` (Section 4.1).
- Setelah berhasil: hash Argon2id disimpan, `must_change_password=false` (admin baru saja menetapkan password sendiri), semua sesi admin yang belum dicabut diberi `revoked_at`, dan audit `ADMIN_PASSWORD_RESET` dicatat dengan actor `cli` dan jumlah sesi yang dicabut. Password tidak pernah masuk audit.
- Pada kegagalan (konfirmasi tidak sama, password ditolak, atau admin belum ada) perintah keluar dengan kode 1 dan password tidak diubah.

## POST /api/v1/device/heartbeat
- Path memakai prefix `/api/v1/device` seperti endpoint device lain, bukan `/device/heartbeat` apa adanya di spec §14.12, agar konsisten dengan `config` dan `sync`.
- Heartbeat tidak mengubah `hw_mac` di tabel `devices`, karena spec menyebut `hw_mac` dilaporkan saat `hello` WS. Nilai dari heartbeat hanya disimpan di JSON payload.
- Field tidak dikenal diabaikan agar firmware lama dan baru bisa berbagi endpoint.
- Tidak ada rate limit khusus untuk heartbeat dalam fase ini.

## P14-e — Manage Card
- Validasi mode dilakukan di route sebelum sesi dibuat: `NEW_CARD` ditolak jika member sudah punya kartu aktif; `REPLACE_CARD` dan `PIN_ONLY` ditolak jika belum ada kartu aktif. Service tetap mengecek di tahap scan.
- Admin memilih Cashier online dari daftar; Cashier offline tidak ditampilkan dan ditolak jika dikirim paksa.
- Alasan nonaktif memakai nilai baku `lost`, `damaged`, `other`, sesuai label di WebUI.
- Buka kunci memakai status `ACTIVE` dari kartu `LOCKED`, bukan endpoint terpisah, agar satu aturan transisi berlaku.

## P14-f — Koreksi Saldo
- Koreksi memakai helper internal ledger (`_debit_internal` / `_credit_internal`) di dalam transaksi route, karena `LedgerService.debit/credit` membuka transaksi sendiri dan akan bentrok dengan query yang sudah berjalan.
- Nominal dari form menerima titik sebagai pemisah ribuan (`5.000` menjadi `5000`).
- Konfirmasi memakai dialog `confirm()` browser, bukan modal HTMX, untuk menjaga sederhana.

## P14-g — Top Up dan Transaksi WebUI
- Ringkasan daftar (jumlah dan total) hanya menghitung baris berstatus COMPLETED; baris dibatalkan tidak ikut total, sesuai 14.8. Untuk transaksi, debit dan kredit juga hanya COMPLETED.
- Daftar ditampilkan maksimal 200 baris terbaru; ada penanda jika terpotong. Paginasi penuh ditunda.
- Agregasi debit dan kredit memakai `iif` SQLite, sesuai database yang dipakai.
- Pencarian member di form top-up memakai submit form biasa, bukan dropdown live HTMX, agar tidak menambah dependensi JS di tahap ini.
- Sidebar disamakan dengan spec 14.3. Menu Cards, Products, Devices, dan Sessions dihapus dari sidebar; Cards diakses dari detail member, dan Sessions dari Settings.

## P14-h — Export
- Export membaca semua baris yang cocok filter, tanpa batas 200 baris. Ukuran file tidak dibatasi pada fase ini.
- Nama file memakai waktu WIB: `top-up-YYYYMMDD-HHMM.csv` dan `transaksi-YYYYMMDD-HHMM.xlsx`.
- Kolom arah di export transaksi ditulis `Debit` atau `Kredit`, dan jumlah selalu positif, agar mudah dijumlahkan di spreadsheet.

## Tools (P15-a)
- Spec §5 tidak menentukan NIK seed. Seed memakai NIK sintetis 16 digit (`3275` + indeks), bukan identitas nyata.
- Saldo seed diisi lewat top-up, bukan `initial_balance`, karena `create_member` menulis saldo langsung tanpa baris ledger.
- `device_simulator.py` memakai paket `websockets` yang sudah tersedia dari `uvicorn[standard]`; tidak ada dependensi baru.
- Lokasi marker backup: `BACKUP_DIR/last_backup.json` (spec tidak menyebut path). Halaman System Information harus membaca path yang sama.
- Kunci perangkat tidak pernah diterima dari argumen CLI, hanya dari env `DEVICE_KEY`, agar tidak tersimpan di riwayat shell.

## Vending API (P15-b)
- Harga produk selalu dibaca server dari slot aktif. Harga dari perangkat diabaikan karena payload tidak memuatnya.
- Stok berkurang hanya saat dispense `ok` (spec §9.4). Saat `PENDING_DISPENSE`, slot belum dikurangi, dan refund otomatis tidak mengubah stok.
- Jika stok sudah 0 saat dispense `ok` (kasus langka karena stok diubah bersamaan), transaksi tetap `COMPLETED` dan stok dipotong sampai nol. Kejadian ini dicatat di log warning. Alasannya: produk sudah keluar dari mesin.
- `items_json` transaksi vending menyimpan `slot_no`, `product_id`, `product_name`, dan `sku` untuk audit dan tampilan.
- Endpoint vending menolak perangkat bertipe Cashier dengan 403 `VALIDATION_ERROR`, karena spec tidak menentukan kode khusus untuk ini.
- Folder media dibaca dari `MEDIA_DIR` (default `./media`), dengan subfolder `products/`.

## Seed slot (P15-c)
- Seed membagi produk per perangkat vending secara berurutan (setengah pertama untuk VND-001, sisanya VND-002). Ini hanya data pengembangan, bukan konfigurasi produksi.
- Stok awal seed 8 dan kapasitas 10. Nilai ini hanya untuk uji, tidak dari spec.

## Cashier dan operator admin (P15-d)
- Spec §14.4 menyebut modal HTMX untuk form singkat. Di sini tambah Cashier memakai halaman sendiri, dan form operator memakai `<details>` di halaman daftar. Alasan: menjaga implementasi sederhana sampai layout dasar stabil. Bisa dipindah ke modal nanti tanpa mengubah rute.
- Device Key ditampilkan sekali di halaman khusus setelah dibuat atau diganti. Tidak ada cara mengambilnya lagi; kehilangan key berarti ganti key.
- Ganti key langsung membuat key lama tidak valid pada request berikutnya. Koneksi WebSocket yang sudah terbuka tidak diputus paksa oleh langkah ini.
- Cabut perangkat mengubah status menjadi REVOKED. Request berikutnya ditolak dengan 401. Riwayat dan baris perangkat tidak dihapus.
- Mode Cashier yang diset admin disimpan di `reported_mode`. Heartbeat dari perangkat dapat menimpanya dengan mode yang dilaporkan perangkat. Perilaku ini perlu dicek saat perangkat nyata tersedia.
- Nomor operator: maksimum + 1. Operator tidak pernah dihapus (hanya nonaktif), jadi nomor tidak dipakai ulang.
- Operator yang dinonaktifkan tidak dapat top-up, tetapi riwayatnya tetap ada.

## Vending admin (P15-e)
- ID produk baru memakai format `PRD-####` (spec §14.11). Produk seed di `tools/seed_data.py` masih `SKU-###`. Keduanya valid karena hanya prefix `PRD-` yang dihitung untuk nomor berikutnya. Menyeragamkan seed ke `PRD-` bisa dilakukan nanti.
- Mengganti produk di slot tidak mengubah stok. Admin harus mengoreksi stok atau mengisi ulang sendiri setelah mengganti produk, karena fisiknya berbeda.
- Mengurangi jumlah slot ditolak bila slot yang dibuang masih berisi produk atau stok. Admin harus mengosongkan slot itu dulu.
- Gambar disimpan di `MEDIA_DIR/products/<PRD-code>_<hash8>.jpg` (default `./media`). Spec menyebut `server/data/media/products/`; path ini bisa diatur lewat env tanpa mengubah kode.
- Gambar lama dihapus setelah gambar baru tersimpan dan sebelum commit. Jika commit gagal, file baru bisa menjadi yatim. Dampaknya hanya ruang disk; file yatim tidak dipakai katalog.
- Thumbnail di halaman admin memakai rute khusus admin, karena `/api/v1/media/products/...` membutuhkan token perangkat.
- Sinkronkan sekarang menaikkan versi katalog. Push `catalog.changed` memakai subscriber `CatalogChangedEvent` yang sudah ada di `main.py`.
- Deskripsi produk hanya untuk WebUI dan tidak dikirim ke perangkat (spec §14.11).

## Settings (P15-f)
- `session_idle_min` dibaca dari tabel `settings` pada setiap request admin. Cookie login tetap memakai `session_idle_minutes` dari env sebagai `max_age`. Akibatnya, sesi di server mengikuti nilai terbaru, tetapi cookie di browser baru ikut berubah setelah login ulang. Ini disengaja untuk menjaga perubahan kecil.
- `config.changed` dikirim ke semua perangkat yang terhubung dan hanya berisi daftar key yang berubah. Perangkat wajib membaca ulang `GET /device/config`. Perangkat yang sedang offline akan mengambil nilai terbaru saat terhubung lagi.
- Status tick background task menunjukkan loop masih berjalan, bukan bahwa setiap siklus berhasil. Error ditangani di masing-masing loop seperti sebelumnya.
- Masking audit berdasarkan nama kunci. Nilai yang disimpan memang sudah tanpa PIN atau NIK, tetapi masking ini jaga-jaga untuk entri masa depan.
- Aturan parameter: `offline_txn_max` tidak boleh melebihi `offline_card_cap`. Top-up tidak punya batas minimum atau maksimum (keputusan owner, spec v1.5). Batas rentang per parameter ada di `app/services/parameters.py`.
- Disk bebas dihitung dari folder server, bukan dari lokasi database atau media.

## Reports (P15-g)
- "UID member" pada laporan adalah `member_code` (format MG-A00001), bukan UID kartu. Kartu tidak dipetakan di laporan.
- Top-up dihitung berdasarkan `created_at`, transaksi berdasarkan `occurred_at` (waktu dari perangkat, sesuai ledger).
- Pemakaian member = pembayaran COMPLETED pada periode. Refund tidak mengurangi pemakaian. Pembayaran yang dibatalkan refund dihitung dua kali sebagai pembayaran dan refund, seperti di tab Transaksi.
- Shortfall: kartu OPEN dihitung untuk semua waktu di ringkasan. Daftar mengikuti periode. Kasus OPEN dari periode lama tetap terlihat di ringkasan dan dapat diselesaikan.
- Uptime: status awal sebelum periode dianggap online. Outage yang mulai sebelum periode tidak dihitung. Perangkat tanpa kejadian dan belum pernah terhubung ditampilkan "-". Outage yang masih berjalan dihitung sampai akhir periode atau sekarang, mana yang lebih awal.
- Penjualan produk: pembayaran tanpa `product_id` di `items_json` tidak dihitung.
- Browser tidak bisa membaca nama printer. Hasil cetak menampilkan nama admin dan waktu cetak.
- XLSX dibuat dari seluruh tab dengan filter yang sama. Grup Transaksi dan Top-up mengikuti pilihan grup saat ini.

## Push WS (P15-h)
- Kartu diubah ke `LOCKED` oleh sync tidak mengirim `cache.invalidate`. Kartu tetap ada di cache perangkat dan status dikirim lewat `card.status_changed`, seperti sebelumnya.
- Saat member di-suspend, perangkat yang sedang offline tidak menerima pesan. Perangkat itu tetap menolak member saat sync karena `MEMBER_SUSPENDED`, dan cache versi di-bump agar perangkat mengambil ulang saat terhubung.
- Ganti key tidak menutup koneksi lama secara otomatis di perangkat. Server menutup socket dengan kode 4003. Perangkat harus terhubung ulang memakai key baru. Key lama ditolak sejak request berikutnya.
- Antrean broadcast memuat `(envelope, target, close_reason)`. Ini perubahan internal di `app/ws/broadcast.py`, tidak terlihat dari luar.

## Riwayat Cashier dan paginasi member (P15-i)
- Aktivitas operator dihitung dari top-up yang berstatus COMPLETED dan diproses operator di perangkat tersebut. Top-up yang sudah dibatalkan tidak dihitung. Operator yang terikat tetapi belum pernah top-up tidak tampil.
- Riwayat top-up Cashier hanya memuat top-up dari perangkat itu (`topup_requests.device_id`). Penarikan atau koreksi saldo tidak termasuk.
- Paginasi riwayat member dihitung dari seluruh transaksi member. Halaman default tetap 1 dan route lain yang memanggil `_detail_context` tidak berubah.

## Simulator offline (P15-j)
- Kartu masuk member cache sebuah perangkat hanya setelah ada pembayaran COMPLETED di perangkat itu. Skenario `offline` karena itu gagal dengan "tidak ada di member cache" bila kartu belum pernah membayar di perangkat tersebut. Jalankan `pay` dulu.
- Cache dikirim dengan `since`. Perubahan saldo lewat top-up dan adjustment menaikkan versi cache. Fixture tes yang langsung memanggil `LedgerService.credit` harus menaikkan versi sendiri, seperti jalur top-up.
- Saldo "sebelum" di skenario diambil dari `balance_snapshot` member cache. Bila snapshot tertinggal dari saldo server, item pertama akan FAIL. Itu sengaja, agar ketidaksesuaian terlihat.

## Identitas perangkat (P16-a)
- Rebuild-v2 melarang `device_id`, tetapi spec v1.3 dan server kita memakainya di banyak tempat. Diputuskan mempertahankan `device_id` dan menambahkan `hw_mac` sebagai identitas fisik, supaya perubahan ke server dan simulator minimal. Ini menyimpang dari aturan rebuild-v2 dan harus disetujui pemilik.
- MAC hanya dipercaya sebagai pernyataan identitas. Autentikasi tetap lewat device key. Pembayaran tidak memakai MAC dari body request.
- Heartbeat adalah satu-satunya jalur yang mengikat MAC. WebSocket hello belum membawa MAC.

## Dashboard Most Used Vending (P16-b)
- Dihitung dari transaksi `PAYMENT` berstatus `COMPLETED` pada perangkat bertipe `vending`. Transaksi yang di-reverse atau ditolak tidak dihitung.
- Jendela waktu memakai UTC naive, sama dengan kartu dashboard yang sudah ada.
- Lokasi kosong ditampilkan sebagai "—".

## Dashboard (P16-c)
- Bucket harian memakai WIB. Pengelompokan dilakukan di Python dari baris transaksi dalam rentang, sudah cukup untuk skala sekarang.
- Online: `ws_connected` dan `last_seen_at` dalam 30 detik terakhir. Ini berbeda dari `ws_connected` saja yang dipakai sebelumnya.
- Recent Activity memakai semua action audit log. Action tanpa label tampil dengan nama aslinya.

## MAC di WebSocket hello (P16-d)
- Heartbeat dan hello memakai aturan ikatan yang sama. Firmware yang mengirim MAC di kedua jalur tidak akan saling bertentangan.
- Penolakan karena MAC tidak mengubah status perangkat. Perangkat tetap ACTIVE, dan admin harus memeriksa penyebabnya.

## firmware-common (P17-a)
- Pemisah baris antrean memakai `|`. Field yang mengandung `|` atau newline ditolak saat enqueue, supaya format log tidak rusak.
- Pesan layar mengikuti spec 6.6 dan 10.2. Pesan untuk aturan yang tidak disebut spec (misalnya "Kartu tidak ada di cache offline") ditulis sendiri dan perlu ditinjau.
- `pinOk` diberikan pemanggil. Pemanggil mendapatkannya dari `verifyOfflinePin` (`mgroup_pin_verifier`), yang menghitung PBKDF2-HMAC-SHA256 dalam C++ murni. Modul itu diuji di host terhadap vektor RFC 7914 dan terhadap verifier yang dihitung server (PIN 4610, salt 00..0f). Port ESP32 hanya menambah glue perangkat keras. `verifyOfflinePin` menolak kartu tanpa verifier atau salt sebelum PIN diperiksa (spec 10.1).

## Alur bayar Cashier (P17-b)
- Respons `NOT_FOUND` dari `GET /transactions/{txn_uuid}` dianggap bukti bahwa server belum memproses transaksi. Karena itu alur offline boleh dicoba. Kalau syarat offline tidak terpenuhi, layar menampilkan "Tidak diproses", bukan "STATUS TIDAK PASTI".
- Kegagalan PIN offline dihitung di entry cache. Pada percobaan PIN yang benar, hitungan direset. Kunci dicek sebelum PIN dibaca, sehingga kartu terkunci tidak memberi sinyal apa pun tentang PIN.
- Pengiriman ulang tidak memakai jeda antar percobaan. Ini sengaja, supaya batas 15 detik ditentukan oleh waktu balasan HTTP. Jeda bisa ditambahkan di adaptor bila perlu.

## Konfigurasi dan sesi (P18-a)
- Semua pembacaan secret memakai `get_settings()`. Perubahan env setelah startup hanya berlaku setelah cache dibersihkan. Di produksi env tidak berubah saat server berjalan, jadi ini tidak menjadi masalah.
- Migrasi 0002–0007 tetap dibiarkan. Merapikannya berarti mengubah riwayat yang mungkin sudah dijalankan di database lain.

## Guard produksi dan media (P18-b)
- `APP_ENV=development` adalah default, supaya pengembangan lokal dan tes tidak berubah. Deployment nyata wajib mengatur `APP_ENV=production`, dan compose sudah mengaturnya.
- Guard hanya memeriksa dua secret placeholder. `DATA_KEY` sudah divalidasi panjang dan format-nya sejak awal, sehingga placeholder-nya gagal lebih dulu.
- Pemeriksaan kekuatan password admin tidak dilakukan. Guard hanya mencegah nilai default.

## Cek saldo hanya online (keputusan pemilik, P18-c)
- Cek saldo selalu mengambil saldo realtime dari server. Cashier dan Vending tidak menampilkan saldo dari cache saat offline. Layar menampilkan bahwa cek saldo memerlukan koneksi.
- Ini menyimpang dari spec v1.3 §6.6 (Cashier saat offline), §8 (`Saldo (offline, per HH:MM)`), dan Decision Log baris 1. Spec belum direvisi. Sampai direvisi, dokumen ini yang berlaku.
- Server sudah online-only: `POST /api/v1/balance-check` memerlukan perangkat terautentikasi dan PIN, tanpa jalur offline.

## Keputusan v1.7 (disepakati pemilik, 2026-12-12)
Sumber: spec v1.7 bagian 17 nomor 40–49.

## QRIS tidak menambah saldo member (asumsi, perlu konfirmasi pemilik)
- Pembayaran QRIS (Xendit) dianggap penjualan langsung: tidak mengkredit saldo member dan tidak membuat baris ledger member.
- Dicatat di `qris_invoices` dan ditampilkan di laporan sebagai bagian terpisah.
- Jika pemilik menginginkan QRIS mengisi saldo member, keputusan ini harus direvisi.
