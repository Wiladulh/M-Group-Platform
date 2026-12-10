# Progress

## Status terkini (per 2026-12-03)

- Perkiraan progres server: sekitar 85–90% dari fitur spec. Ini perkiraan, bukan hitungan resmi.
- Server sudah mencakup: member, kartu, top-up, transaksi, admin cashier dan vending, katalog dan gambar produk, sinkronisasi, laporan, settings, export, dashboard, identitas perangkat (MAC chip), dan simulator perangkat.
- Firmware belum berfungsi di perangkat fisik. Belum ada transaksi NFC sungguhan.

### Keputusan pemilik yang berbeda dari spec v1.3

- **Cek saldo hanya online** (saldo diambil realtime dari server). Spec sudah direvisi ke v1.4 (§6.6, §8, dan Decision Log baris 1, PR #60). Firmware tidak boleh mengimplementasikan cek saldo offline.
- **Gambar produk hanya di Vending.** Cashier tidak menampilkan produk, sesuai spec.

### Sisa pekerjaan server

- WebUI: pencarian member live (HTMX); detail top-up dengan informasi operator untuk sumber Cashier; tab Activity per perangkat; status PIN "Terkunci" yang hanya membaca status kartu; riwayat sinkronisasi (`pending_sync_log`) dan perbandingan versi dari heartbeat di tab Sinkronisasi; modal HTMX; durasi sejak status berubah di tabel perangkat; antrean bermasalah di alert dashboard; penolakan UID tidak dikenal di Antrean Bermasalah; screenshot per menu pada 1280 dan 390 px.
- Protokol dan perangkat: `WS_PROTOCOL.md`; `catalog.changed` via WebSocket; pengujian otomatis binding end-to-end lewat `--scan-uid`; pengurangan stok untuk transaksi offline yang tersinkron.
- Dokumentasi: state machine transaksi dan binding sebagai Mermaid; BOM dengan jumlah dan harga.
- Deployment: build Docker dan `docker compose up`; persistensi media lewat unggah gambar di container.

### Sisa pekerjaan firmware

- `firmware-common`: verifikasi PIN PBKDF2, penulisan file dengan fsync, WiFi, WebSocket, HTTP, sinkronisasi batch, state machine Cashier dan Vending, portal provisioning, dan `platformio.ini`.
- Cashier: adaptor HTTP ke server, layar, NFC, keypad, PBKDF2 di ESP32, serta penanganan `force_disconnect` dan `cache.invalidate`.
- Vending: belum ditulis sama sekali (state machine, servo, katalog, unduh gambar).
- Layar Check Balance di Cashier dan Vending (online saja, sesuai keputusan di atas).

### Catatan dokumen

Entri sejarah dipertahankan. Item yang sudah ditutup di tahap berikutnya diberi penanda "→ ditutup …". Item yang belum ditutup tetap seperti aslinya.

## P13-FIX1 — DONE (CI green on release target)

- Status: DONE; CI green on the release target SHA.
- Cleanup HEAD: acab77e (temporary workflow removed; no workflow run/status check was returned for this cleanup commit).
- Tag: v0.2.1-ws-binding @ 930d2dc (annotated).
- Tests: 218 passed.
- Coverage: 91.20%.
- Note: REFUNDED status reverted to DISPENSE_FAILED per spec §5.
  Refund is recorded as a separate `REFUND` ledger row, not a status.

## P13-FIX2 — DONE (merged)

- Status: DONE. PR #2 merged to `main`.
- Merge commit: 70202b6
- Tests: 221 passed
- Coverage: 91.20%
- Change: `cli.py` `BALANCE_STATUSES` no longer contains stale `REFUNDED`
  (refunds are separate REFUND ledger rows per spec §5).
- Add: regression test `test_cli_balance_statuses.py` (minimal guard;
  root cause of prior `I001` failures resolved by structure alignment,
  specific trigger not identified — see technical debt below).
- Technical debt: `I001` failures on the initial test file structure
  (multiline docstring + single import) were resolved by aligning the
  structure with `test_cli_seed.py`/`test_ledger.py` (single-line docstring
  + multi-import). Specific Ruff 0.17.4 trigger not confirmed due to lack
  of `ruff check --diff` in CI. Revisit in P15 with local `ruff` access.

## P14 — WebUI 3a (selesai; sisa item ada di Status terkini)

- Baseline: spec v1.3 §14 + Decision Log #21 (single admin, no RBAC).
- Scope: auth, layout, dashboard, member, top-up, transactions.
- Deferred: Cashier/Vending/Products/Reports/Settings (P15).
- Deferred: QRIS/Xendit (post-v1.3, see docs/ASSUMPTIONS.md A-P14-03).

## P14-a — Frontend Foundation — DONE

- Status: DONE. Semua checkpoint (CP1-CP5) selesai.
- Branch: p14-a-cp1. Commit terakhir sebelum merge: c6b8a9c; merge commit: a42c25e.
- Tests: 224 passed (221 baseline + 3 smoke test).
- Coverage: 91.11% (turun 0.09% dari 91.20% baseline; bukan regresi fungsional, hanya penambahan file test).
- Ruff: clean (check + format).
- Tailwind: v3.4.17 standalone CLI, pinned, tanpa CDN/Node. Build via temporary workflow.
- Files: pyproject.toml (+jinja2), .gitignore (+binary), tailwind.config.js, input.css, app.css, app.js, base.html, main.py (mount static + Jinja2Templates + endpoint /), test_web.py.
- Smoke tests: test_home_page, test_static_css, test_static_js.
- Technical debt I001: tetap. Revisit P15.
- Warning pre-existing (catat untuk P15):
  - pytest-asyncio loop scope belum ditetapkan.
  - Starlette httpx deprecation warning di testclient.
- Out of scope P14-a (deferred): auth, dashboard, member, topup, transactions, RBAC, QRIS/Xendit, vendor libraries (HTMX/Alpine/Chart.js).

## Audit status cabang P14 (2026-11-25, historis)

Semua item di daftar 'Belum' pada bagian ini sudah dikerjakan di P14-d sampai P15-g.

Cabang P14-b dan P14-c di remote belum pernah di-merge ke `main` dan belum tercatat di dokumen ini. Hasil verifikasi:

- `p14-b-cp4` (auth, rate limit, audit, sesi, dashboard): sudah berisi fitur login admin, rate limit, audit log, dan dashboard. Model `login_attempts` dan migrasi `0008` sudah ada.
- `p14-c-cp1` (dibangun di atas `p14-b-cp4`): menambahkan daftar member, form registrasi member (service `members`, router `members`, template `admin/members/`), dan test `test_web_members.py`.
- Hasil verifikasi pada `p14-c-cp1`: 267 test lulus. Coverage total sekitar 89,5% (gate 70%). `ruff check` dan `ruff format --check` gagal hanya karena urutan import di `tests/test_web_members.py`, dan itu sudah diperbaiki pada cabang `p14-c-members`.
- Belum ada: detail member, edit member, manajemen kartu (Manage Card), top-up WebUI, transactions, cashier, vending, reports, settings, export. Semua ini masih menjadi sisa P14 dan P15.
- Catatan: cabang `p14-b-cp1` sampai `p14-b-cp3` berisi commit CI sementara (`temporary verification workflow`). Workflow itu sudah dihapus pada commit terakhir masing-masing, dan tidak ikut ke `main`.

## P14-c — Member list dan registrasi (verified, branch `p14-c-members`)

- Tests: 267 passed. Ruff check dan format clean setelah perbaikan urutan import.
- Lanjut berikutnya: detail member, edit member (termasuk NIK, lihat ASSUMPTIONS), dan Manage Card.

## P14-d — Detail dan edit member (branch `p14-d-member-detail-edit`)

- Status: selesai untuk detail, edit profil, perubahan status, dan lihat NIK. Manage Card (pasang atau ganti kartu) belum dikerjakan; bergantung pada alur binding Cashier.
- Route baru: `GET /admin/members/{id}`, `GET,POST /admin/members/{id}/edit`, `POST /admin/members/{id}/status`, `POST /admin/members/{id}/reveal-nik`. ID tidak ada menghasilkan 404.
- Halaman detail memuat grup A (identitas, NIK tersembunyi), B (kartu aktif dan riwayat kartu, read-only), C (saldo, total top-up, total pemakaian), dan D (50 transaksi terakhir).
- Edit: NIK kosong berarti tidak berubah. NIK baru dihitung ulang blind index-nya dan harus unik. Audit mencatat `MEMBER_UPDATED` dengan `NIK diubah`, tanpa nilai NIK.
- Status: nonaktifkan atau aktifkan wajib disertai alasan. Setiap perubahan dicatat di audit (`MEMBER_STATUS_CHANGED`) dan menaikkan versi cache member agar unit menerima delta.
- Lihat NIK: hanya lewat POST dengan CSRF, dicatat di audit (`MEMBER_NIK_REVEALED`).
- Perbaikan: form registrasi dan edit sebelumnya mengembalikan 400 generik saat field wajib kosong (handler global untuk `RequestValidationError`). Sekarang field diterima sebagai opsional dan divalidasi oleh Pydantic, sehingga pesan error tampil di form (422).
- Test: 11 test baru di `tests/test_web_member_detail.py`. Total 278 passed, coverage ~89,9%, ruff check dan format clean.
- Belum: paginasi riwayat saldo → ditutup P15-i. Push WebSocket `cache.invalidate` saat suspend → ditutup P15-h. Manage Card → ditutup P14-e. Activity tabs per perangkat → masih terbuka.

## P14-e — Manage Card (branch `feat/manage-card`)

- Route baru: `GET,POST /admin/members/{id}/card`, `GET /admin/bind-sessions/{uuid}` (auto-refresh 2 detik), `POST /admin/bind-sessions/{uuid}/cancel`, `POST /admin/cards/{id}/status`.
- Pasang kartu baru, ganti kartu, dan reset PIN memakai `BindingService` yang sudah ada. Setelah sesi dibuat, route langsung mengirim `bind.start` ke Cashier yang online. Jika Cashier offline, sesi ditolak dengan pesan.
- Batalkan sesi mengirim `bind.cancel` ke Cashier.
- Nonaktifkan kartu wajib alasan `lost`, `damaged`, atau `other`. Aktifkan kembali dan buka kunci kartu `LOCKED` mengatur ulang `pin_fail_count` ke 0.
- Setiap perubahan status kartu menaikkan versi cache member dan dicatat di audit `CARD_STATUS_CHANGED` dengan UID yang dimasking.
- Test: 9 test baru di `tests/test_web_cards.py`. Total 296 passed, coverage ~89,7%, ruff clean.
- Belum: tampilan PIN status "Terkunci" memakai status kartu `LOCKED` saja (masih terbuka). Push WS `cache.invalidate` saat kartu dinonaktifkan → ditutup P15-h.

## P14-f — Koreksi Saldo (branch `feat/balance-adjustment`)

- Route baru: `POST /admin/members/{id}/adjust` (arah tambah atau kurangi, nominal, alasan wajib). Form ada di bagian C halaman detail, dengan konfirmasi sebelum kirim.
- Setiap koreksi menjadi baris `transactions` bertipe `ADJUSTMENT`, `source=ADMIN`, `device_id` NULL, `performed_by=ADMIN`, dan `txn_uuid` dibuat server. Alasan disimpan di kolom `note`.
- Pengurangan yang membuat saldo negatif ditolak dengan `INSUFFICIENT_BALANCE` dan saldo tidak berubah.
- Allowance dihitung ulang lewat helper ledger. Versi cache member dinaikkan, dan audit `BALANCE_ADJUSTED` mencatat saldo sebelum dan sesudah.
- Test: 5 test baru di `tests/test_balance_adjustment.py`.

## P14-g — Top Up dan Transaksi WebUI (branch `feat/topup-transactions`)

- Halaman baru: `/admin/topups` (daftar dengan filter periode, member, sumber, status; ringkasan jumlah dan total selesai), `/admin/topups/new` (cari member, nominal dengan tombol cepat dan estimasi saldo, `request_uuid` untuk idempoten), `/admin/topups/TU-000123` (detail dan batalkan dengan alasan), `/admin/transactions` (daftar ledger hanya baca dengan filter lengkap), `/admin/transactions/T-000123` (detail per grup spec 14.9).
- Layanan tulis top-up (`AdminTopupService`) sekarang menaikkan versi cache member saat top-up dibuat dan dibatalkan.
- Menu sidebar disamakan dengan spec 14.3: Dashboard, Member, Top Up, Transactions, Cashier, Vending, Reports, Settings. Halaman Cashier, Vending, dan Reports belum ada dan akan menjadi 404 sampai P15.
- Test: 10 test baru di `tests/test_admin_ledger_pages.py`. Total 311 passed, ruff bersih.
- Belum: export CSV dan XLSX → ditutup P14-h. Pencarian live dengan HTMX (masih terbuka). Detail top-up dengan informasi operator untuk sumber Cashier (masih terbuka).

## P14-h — Export CSV dan XLSX (branch `feat/exports-and-tools`)

- Route: `GET /admin/topups/export?format=csv|xlsx` dan `GET /admin/transactions/export?format=csv|xlsx`. Filter sama dengan halaman daftar, tanpa batas 200 baris.
- CSV: UTF-8 dengan BOM, pemisah koma, header Bahasa Indonesia, angka mentah tanpa pemisah ribuan.
- XLSX: satu sheet, header tebal dan dibekukan, kolom jumlah berformat `"Rp "#,##0`.
- Tombol CSV dan XLSX di halaman Top Up dan Transaksi mempertahankan filter aktif.
- Test: 4 test baru di `tests/test_exports.py`.

## P15-a — Tools: seed, device simulator, backup (branch `feat/tools-seed-simulator`)

- `tools/seed_data.py`: memanggil `seed-minimal` (admin dari env, 3 perangkat CSH-001, VND-001, VND-002), lalu 10 produk dan 20 member. Saldo diisi lewat `AdminTopupService` (dua top-up per member, 40 total), sehingga ledger tetap konsisten. Jalankan ulang aman: baris yang sudah ada dilewati.
- Diverifikasi: database SQLite sementara, migrasi head, seed dua kali (run kedua: 0 produk, 0 member baru), `verify-ledger` OK untuk 20 member.
- `tools/device_simulator.py`: subperintah `heartbeat`, `ws`, `reconnect`. Kunci perangkat dibaca dari env `DEVICE_KEY`, bukan argumen.
  - Diverifikasi terhadap uvicorn lokal: heartbeat HTTP 200, WebSocket hello_ok, putus-sambung 3/3 berhasil, kunci salah ditolak 401.
  - Belum diverifikasi: alur binding end-to-end (`--scan-uid` menjawab `bind.start`). Kodenya ada, tetapi belum diuji karena butuh sesi bind dari WebUI.
  - Belum ada: skenario offline, sinkronisasi katalog, dan shortfall → ditutup P15-j.
- `tools/backup.sh`: salinan SQLite memakai API backup (aman saat WAL), `PRAGMA integrity_check` pada salinan, salin `MEDIA_DIR`, tulis marker `BACKUP_DIR/last_backup.json`, dan retensi `KEEP` (default 14).
  - Diverifikasi: backup 266 KB dengan integrity ok, marker tertulis.
- Belum: System Information membaca marker backup → ditutup P15-f.

## P15-b — Endpoint vending (branch `feat/vending-api`)

- `GET /api/v1/vending/catalog`, `POST /api/v1/vending/payments`, `POST /api/v1/vending/payments/{txn_uuid}/dispense-result`, `GET /api/v1/media/products/{file}`.
- Pembayaran memakai `PaymentService` yang sama untuk PIN, cek clock, dan `assert_can_spend_online`. Debit lewat `_debit_internal`, lalu status `PENDING_DISPENSE`.
- Dispense `ok` menyelesaikan transaksi dan mengurangi stok (tidak pernah di bawah nol). Dispense `failed` memakai `fail_pending_dispense`, sehingga refund penuh tercatat.
- Diuji: 12 tes baru di `tests/test_vending_api.py`. Suite penuh: 327 lulus, coverage 89,86%.
- Belum: `catalog.changed` via WS belum dikirim (masih terbuka). Versi katalog sudah naik sejak halaman admin Vending dibuat di P15-e. Pengurangan stok untuk transaksi offline yang tersinkron tidak diubah di sini (masih terbuka).

## P15-c — Seed slot vending (branch `feat/seed-vending-slots`)

- `tools/seed_data.py` kini membuat `vending_slots`: slot 1..`slot_count` setiap perangkat vending, diisi produk. VND-001 mendapat SKU-001..005 dan VND-002 mendapat SKU-006..010, stok 8, kapasitas 10.
- Idempotent: menjalankan ulang tidak membuat duplikat.
- Diuji: 2 tes baru (`tests/test_seed_data.py`), suite penuh 329 lulus. Diverifikasi juga di database baru: 10 slot, dan run kedua tidak menambah apa pun.

## P15-d — Admin Cashier dan operator (branch `feat/cashier-admin`)

- Halaman `/admin/cashiers`: daftar, tambah (`/new`), detail dengan konfigurasi, ganti Device Key, dan cabut perangkat. Riwayat komunikasi 50 terakhir dari `device_events`.
- Halaman `/admin/cashiers/operators`: daftar operator, tambah, edit nama dan Cashier terikat, ganti PIN, buka kunci, aktif/nonaktif.
- Layanan: `devices_admin.py` (ID berurutan, key sekali tampil, hanya hash disimpan) dan `operators_admin.py` (nomor otomatis, PIN 6 digit lewat `validate_operator_pin`, bindings).
- Semua aksi tulis mencatat audit. PIN dan Device Key tidak pernah masuk audit.
- Diuji: 19 tes (`tests/test_web_cashiers.py`). Suite penuh 348 lulus, coverage 89,45%.
- Belum: Riwayat tab Top-up dan Operator Activity → ditutup P15-i. Push WebSocket saat cabut atau ganti key → ditutup P15-h. Halaman Vending → ditutup P15-e.

## P15-e — Admin Vending, slot, dan produk (branch `feat/vending-admin`)

- `/admin/vendings`: daftar, tambah (jumlah slot 1-16, key sekali tampil, slot kosong dibuat), detail dengan tab Ringkasan, Slot dan produk, Sinkronisasi, Riwayat, dan Konfigurasi. Ganti key, cabut, dan sinkronkan sekarang.
- Slot: pasang produk aktif, kapasitas, tipe servo dan parameternya, isi ulang (tidak melebihi kapasitas), dan koreksi stok. Setiap perubahan mencatat audit dengan before/after dan menaikkan versi katalog. Slot dengan stok di bawah 2 ditandai.
- `/admin/vendings/products`: daftar, tambah (ID `PRD-0001` otomatis), edit nama, harga, dan deskripsi, aktif/nonaktif (tidak pernah dihapus), unggah dan hapus gambar.
- Gambar diproses menjadi JPEG 160x160 dengan crop tengah, maksimal 20 KB, dan SHA-256 dihitung dari file hasil.
- Diuji: 16 tes baru (`tests/test_web_vendings.py`), termasuk end-to-end katalog yang dibaca perangkat setelah diatur dari admin. Suite penuh 364 lulus, coverage 89,09%.
- Belum: riwayat Sinkronisasi dengan `pending_sync_log`, perbandingan versi per perangkat dari heartbeat (hanya data mentah yang ditampilkan), dan modal HTMX.

## P15-f — Settings: parameter, informasi sistem, audit log (branch `feat/settings-admin`)

- `/admin/settings/profile`, `/system`, `/parameters` (GET dan POST), `/audit`. Tab navigasi juga dipasang di halaman password dan sesi.
- Parameter §10.7 dibaca dari tabel `settings` dengan validasi rentang dan aturan lintas-field. Simpan hanya menulis nilai yang berubah, mencatat audit `PARAMETERS_UPDATED` (before/after), dan mengirim `config.changed` ke semua perangkat terhubung.
- Wiring: `session_idle_min` sekarang dipakai untuk sliding expiry sesi admin di setiap request. Sebelumnya masih dari env. `GET /device/config` juga menambah `offline_max_window_h` dan `offline_queue_max`.
- System Information: versi aplikasi (dari `pyproject.toml`), versi API, schema Alembic, waktu server UTC dan WIB, uptime, status database dan ukuran file, jumlah koneksi WebSocket, disk bebas, ringkasan perangkat, parameter offline efektif, dan backup terakhir dari `last_backup.json`.
- Status background task: setiap loop mencatat tick setelah satu siklus (`task_status.mark`).
- Audit log: filter aktor, aksi (daftar dari nilai yang benar-benar ada), entitas, dan tanggal WIB. Paginasi 50 baris. Nilai before dan after dimasking untuk kunci yang mengandung pin, password, key, hash, nik, token, atau secret.
- Diuji: 21 tes baru (`tests/test_admin_settings.py`). Suite penuh 385 lulus, coverage 89,36%.
- Belum: halaman Reports dengan 8 tab.

## P15-g — Reports (`/admin/reports`, spec §14.12)

- Delapan tab: Transaksi, Top-up, Saldo Member, Penjualan Produk, Shortfall dan Kerugian, Antrean Bermasalah, Kartu Nonaktif (Offline), Uptime Perangkat.
- Filter periode: Hari ini, Kemarin, 7 hari terakhir (default), 30 hari terakhir, Kustom (maksimal 366 hari). Batas hari WIB, disimpan UTC.
- Pengelompokan: Transaksi (Tanggal, Perangkat, Member 50 teratas), Top-up (Tanggal, Admin, Operator, Cashier dengan WebUI sebagai bucket sendiri).
- Saldo Member: pencarian dan urutan. Saldo sekarang tidak mengikuti periode. Total saldo beredar ditampilkan di atas tabel.
- Shortfall: tombol Tandai selesai dengan catatan wajib (minimal 3 karakter), diaudit sebagai `SHORTFALL_RESOLVED`.
- Export: CSV untuk tab aktif (UTF-8 BOM, header Indonesia, angka mentah). XLSX untuk semua tab, satu sheet per tab, kolom rupiah diformat. Nama file `mgroup-<tab>-<YYYYMMDD>-<YYYYMMDD>`.
- Cetak: CSS cetak menyembunyikan sidebar dan tombol. Judul, periode, waktu cetak, dan nama pencetak ditampilkan.
- Diuji: 17 tes baru (`tests/test_admin_reports.py`). Suite penuh 402 lulus, coverage 89,95%.
- Belum: penolakan tanpa member (UID tidak dikenal) belum tampil di Antrean Bermasalah (masih terbuka). Riwayat ada di `pending_sync_log.detail_json`.

## P15-h — Push WS untuk kartu nonaktif, member suspend, dan key dicabut/diganti

- Nonaktifkan kartu (`INACTIVE`) mengirim `cache.invalidate` dengan UID kartu ke semua perangkat terhubung.
- Suspend member mengirim `cache.invalidate` dengan UID seluruh kartu member tersebut. Aktifkan kembali tidak mengirim apa pun.
- Ganti key atau cabut perangkat mengirim `force_disconnect` (alasan `key_rotated` atau `revoked`) ke perangkat target, lalu menutup socket-nya dengan kode 4003. Pemutusan berjalan lewat jalur disconnect biasa, sehingga status online dan event OFFLINE tetap tercatat.
- Diuji: 9 tes baru (`tests/test_ws_invalidation.py`). Suite penuh 411 lulus, coverage 90,02%.
- Belum: dokumen `WS_PROTOCOL.md` belum ditulis. Firmware belum mengimplementasikan `force_disconnect` dan `cache.invalidate`.

## P15-i — Riwayat top-up dan aktivitas operator di Cashier; paginasi riwayat saldo member

- Detail Cashier: menambah **Riwayat top-up** (50 terakhir: waktu WIB, member, nominal, operator, status) dan **Aktivitas operator** (jumlah top-up selesai, total nominal, dan waktu terakhir per operator).
- Detail member: riwayat saldo dipaginasi 50 baris per halaman dengan `?page=N`. Halaman di luar rentang dibatasi ke halaman terakhir.
- Diuji: 5 tes baru (`tests/test_cashier_history.py`). Suite penuh 416 lulus, coverage 90,20%.

## P15-j — Skenario simulator: pembayaran online, offline -> sync, shortfall (acceptance §16.14)

- `tools/device_simulator.py pay`: satu pembayaran online lewat `POST /api/v1/payments`. PIN dibaca dari `CARD_PIN`.
- `tools/device_simulator.py offline`: membaca member cache, mengirim batch offline dengan `offline_ts` berurutan (default dikirim terbalik untuk menguji pengurutan server), mencocokkan setiap item dengan rantai saldo, lalu mengirim ulang batch yang sama. Hasilnya PASS atau FAIL per item dan exit code 1 bila ada yang gagal.
- Diuji in-process lewat `TestClient` (`tests/test_device_simulator.py`, 6 tes): urutan waktu diterapkan walaupun batch dikirim terbalik, shortfall menjadi `REJECTED` dengan `INSUFFICIENT_AT_SYNC`, kirim ulang tidak mendebit dua kali, retry pembayaran online dengan `txn_uuid` sama hanya sekali debit, dan PIN salah tidak mendebit.
- Suite penuh 422 lulus, coverage 90,22%.
- Belum otomatis: binding via WS dan reconnect WS (`ws` dan `reconnect`) sudah diuji manual terhadap uvicorn, belum masuk tes otomatis.

## P16-a — Identitas fisik perangkat dari M-Group (adopsi rebuild-v2)

- Keputusan: identitas fisik = MAC chip (`hw_mac`, sama dengan `ESP.getEfuseMac()` di firmware rebuild-v2). `device_id` tetap sebagai ID operasional, dan device key tetap satu-satunya kredensial autentikasi. Admin tetap sesi cookie + CSRF (spec §17).
- Heartbeat mengikat `hw_mac` pada pengiriman pertama, dengan nilai huruf besar. MAC yang berbeda ditolak `HARDWARE_MISMATCH` (409). MAC yang sudah dipakai perangkat lain ditolak `HARDWARE_ALREADY_BOUND` (409). Heartbeat tanpa MAC tidak mengubah ikatan.
- Migrasi `0009`: unique index parsial pada `devices.hw_mac`. Diuji upgrade, downgrade, dan upgrade ulang dari database kosong.
- Diuji: 6 tes baru (`tests/test_hardware_identity.py`). Suite penuh 428 lulus, coverage 90,19%.

## P16-b — Dashboard: Most Used Vending dan pemilih periode (adopsi WebUI v1, per layar)

- Ditambahkan panel "Most Used Vending" di `/admin` (spec §14.6): peringkat mesin vending berdasarkan pembelian `PAYMENT` berstatus `COMPLETED`.
- Pemilih periode memakai 7 dan 30 hari sesuai spec §14.6, bukan rentang 1d–1y dari v1.
- Layanan baru `app/services/dashboard_stats.py`. Route `/admin` menerima `?days=` dan nilai selain 7/30 jatuh ke 7.
- Diuji: 4 tes baru (`tests/test_dashboard_vending.py`). Suite penuh lulus, coverage 90,37%.
- Belum dicakup: grafik 4-chart dari spec §14.6 dan fragmen HTMX → ditutup P16-c.
- Promosi dikeluarkan dari cakupan atas keputusan pemilik.

## P16-c — Dashboard lengkap sesuai spec §14.6

- Kartu: "Transaksi Hari Ini" sekarang menghitung `PAYMENT` `COMPLETED` saja (spec), dengan catatan total nominal. Cashier dan Vending menampilkan jumlah online.
- Grafik 4 (Chart.js lokal, `app/static/vendor/chart.umd.js`): aktivitas harian, nilai transaksi harian, nilai top-up harian, dan transaksi per device. Rentang 7 atau 30 hari, default 7, hari tanpa data bernilai 0. Data dari `GET /admin/dashboard/charts?days=`.
- Fragmen HTMX (`htmx.min.js` lokal): `/admin/dashboard/cards` dan `/alerts` diperbarui tiap 30 detik, `/admin/dashboard/devices` tiap 10 detik. `/activity` dimuat bersama halaman.
- Recent Activity: 15 baris gabungan dari transaksi dan audit log, terbaru di atas.
- Status perangkat: Online berarti WebSocket terhubung dan ping terakhir ≤ 30 detik. Baris merah jika offline lebih lama dari `device_offline_alert_s`.
- Alert hanya tampil bila jumlahnya > 0: shortfall OPEN, slot stok < 2, perangkat offline lama, kartu LOCKED. Antrean bermasalah belum disertakan.
- Diuji: 10 tes baru (`tests/test_dashboard_charts.py`), dua tes lama di `tests/test_web_dashboard.py` disesuaikan dengan definisi kartu spec. Suite penuh lulus, coverage 90,40%.
- Belum dicakup: durasi sejak status berubah pada tabel perangkat, dan antrean bermasalah pada alert.

## P16-d — MAC chip di WebSocket hello (spec §13)

- `hello` menerima `hw_mac` opsional. Nilai pertama diikat dalam huruf besar, sama dengan jalur heartbeat (P16-a).
- MAC berbeda ditolak dengan close code 4003 dan alasan `HARDWARE_MISMATCH`. MAC milik perangkat lain ditolak dengan `HARDWARE_ALREADY_BOUND`. Dalam kedua kasus, `last_seen_at` tidak diperbarui dan koneksi tidak didaftarkan.
- Hello tanpa MAC tetap diterima dan tidak mengubah ikatan yang ada.
- Diuji: 4 tes baru (`tests/test_ws_hello_hardware.py`). Ini tes handshake WebSocket otomatis pertama. Suite penuh lulus.

## P16-e — Dokumentasi dan deployment (sesuai spec §15)

- Ditambahkan: `README.md` (root), `docs/DEPLOY.md`, `docs/HARDWARE.md` (pin dari spec §6 dan §9, wiring, catu daya servo, BOM), `docs/WEBUI.md` (peta menu dan hak akses), dan diagram Mermaid Pay, Offline sync, dan member cache di `docs/ARCHITECTURE.md`.
- Ditambahkan: `server/Dockerfile`, `server/docker-compose.yml`, `server/.dockerignore`. Image dijalankan sebagai user non-root, dan migrasi berjalan saat start.
- Belum dikerjakan: screenshot WebUI per menu pada 1280 dan 390 px (Playwright), state machine transaksi dan binding sebagai Mermaid, dan `BOM` dengan jumlah dan harga.
- Belum diverifikasi: build image dan `docker compose up`. Daemon Docker tidak tersedia di lingkungan ini.

## P17-a — firmware-common: mesin offline (spec §10), ditulis ulang tanpa kode M-Group

- Ditulis dari spec, bukan dari M-Group. Kode v2 M-Group memakai `/api/v2` dan `X-Device-Key`, dan tidak dipakai sebagai logika.
- Modul: aturan pembayaran offline 1–7 berurutan (`mgroup_offline_policy`), cache 100 member dan kunci PIN lokal 3 kegagalan (`mgroup_member_cache`), antrean `payload|crc32` dengan `offline_spent_local` (`mgroup_pending_queue`), dan util MAC, `txn_uuid`, CRC-32 (`mgroup_util`).
- Pin Cashier dan Vending dari spec §6.1, §6.2, dan §9.1 ditulis sebagai header konstanta (`pins_cashier.h`, `pins_vending.h`).
- Verifikasi: tes native g++ `-Werror`, 158 cek lulus. Build ESP32 tidak dijalankan sesuai keputusan pemilik untuk tahap ini.
- Belum ada: verifikasi PIN PBKDF2, penulisan file dan fsync, WiFi, WebSocket, HTTP, sinkronisasi batch, state machine Cashier dan Vending, portal provisioning, dan `platformio.ini`.

## P17-b — Alur bayar Cashier (spec 6.5 dan 6.6)

- `firmware-cashier/core/cashier_pay`: alur mode manual dengan `ServerLink` dan `Clock` sebagai antarmuka. Kirim ulang dengan `txn_uuid` yang sama maksimal 3 kali dalam 15 detik. Jika tanpa balasan, status diperiksa. Jika status tetap tidak diketahui, alur offline dicoba. Jika tetap tidak memenuhi syarat, layar menampilkan `STATUS TIDAK PASTI`.
- Saat pembayaran online berhasil, entry cache diperbarui dengan saldo baru (spec 10.1).
- Tes host: 39 cek lulus, termasuk jendela 15 detik, status yang dikonfirmasi server, kunci PIN lokal, dan kartu nonaktif. Dijalankan juga dengan AddressSanitizer dan UBSan tanpa error.
- Belum ada: adaptor HTTP ke server sungguhan, layar, NFC, keypad, dan PBKDF2 di ESP32. Tes terhadap server lokal adalah langkah berikutnya.

## P18-a — Koreksi review Gemini (konfigurasi dan kontrak sesi)

- `binding.py`, `security/pins.py`, dan `security/encryption.py` memakai `get_settings()` yang di-cache, bukan `Settings()` yang membaca env setiap pemanggilan.
- Cache dibersihkan di `conftest.py` sebelum dan sesudah setiap tes (autouse). Tes keamanan membersihkan cache setelah setiap perubahan env lewat helper `_setenv`. Kode produksi tidak berubah untuk keperluan tes.
- Kontrak sesi `PaymentService` didokumentasikan: sesi tanpa penulisan yang belum di-flush, dan layanan mengelola commit-nya sendiri. Perilaku tidak berubah.
- Tidak dikerjakan: merapikan migrasi 0002–0007. Migrasi yang sudah ada tidak diubah.
- Diuji: suite penuh lulus, coverage 90,53%, lint bersih.

## P18-b — Koreksi review ChatGPT (media persisten, guard produksi)

- Media produk: `MEDIA_DIR` di compose sekarang `/app/server/data/media`, sehingga gambar ikut volume `./data`. Sebelumnya `./media` berada di luar volume dan tidak bisa ditulis oleh user non-root.
- `APP_ENV` baru (default `development`). Compose mengatur `production`. Di mode production, start ditolak jika `ADMIN_PASSWORD` atau `PIN_PEPPER` masih nilai default.
- Guard memakai `ProductionConfigError` (bukan `ValueError`), supaya Pydantic tidak menyertakan input dan tidak mencetak `DATA_KEY` ke log. Pesan error tanpa secret dan proses keluar dengan kode 1.
- `DEPLOY.md` dikoreksi: klaim backup media diperjelas dengan `MEDIA_DIR=./data/media` dan `DATABASE_URL`.
- Diuji: 4 tes guard baru (`tests/test_config_guard.py`), termasuk tes bahwa pesan error tidak memuat secret. Suite penuh lulus, coverage 90,55%.
- Belum diuji: Docker build (daemon tidak tersedia). Persistensi media belum diuji dengan unggah gambar sungguhan lewat container.

## P18-c — Tindak lanjut audit (PR #37, merged)

- Tes flaky: loop latar lifespan dimatikan di pytest lewat `BACKGROUND_LOOPS_ENABLED=false` (conftest). Loop berbagi koneksi `StaticPool` dengan tes, dan iterasi pertamanya langsung berjalan. Tes `test_all_four_loops_registered_in_lifespan` mengaktifkan flag secara eksplisit. Penyebab kegagalan intermiten `test_shrinking_slots_is_blocked_while_slot_is_occupied` belum berhasil direproduksi sebelum atau sesudah perubahan. Suite penuh lulus 3 kali berturut-turut.
- `SECURE_COOKIES`: `APP_ENV=production` dengan `SECURE_COOKIES=false` menulis peringatan di log. Nilainya tidak dipaksa `true`, karena akses HTTP lokal akan gagal login.
- Bandit: 3 temuan LOW B105 ditandai `nosec` karena false positive. Bandit ditambahkan ke dev extras dan ke langkah CI (`.github/workflows/ci.yml`).
- Tes baru: `tests/test_image_convert.py` (5 tes: kosong, lebih dari 5 MB, bukan gambar, format tidak diizinkan, PNG valid), `tests/test_background_loops_flag.py` (2 tes), dan 2 tes di `tests/test_config_guard.py`.
- Diuji: ruff dan bandit bersih. Suite penuh lulus, coverage 90,03%.
- `ResourceWarning: unclosed database` (sebelumnya 25–31 per run) ditutup di P18-f, kecuali 1 warning yang hanya muncul saat beberapa tes berjalan bersama.
- Keputusan pemilik: cek saldo hanya online. Ini menyimpang dari spec v1.3 §6.6, §8, dan Decision Log baris 1. Server sudah online-only (`POST /api/v1/balance-check`). Yang perlu direvisi adalah spec, dan firmware tidak boleh menyediakan cek saldo offline.

## P18-d — Remediasi audit ChatGPT (docs/audit-chatgpt.txt)

Enam temuan sudah diverifikasi terhadap kode, lalu diperbaiki dalam PR terpisah.

- Temuan 1 (PR #44): txn_uuid duplikat dalam satu batch sync ditolak (422). Respons diurutkan menurut posisi input.
- Temuan 2 (PR #45): member-cache hanya memuat kartu dan member ACTIVE (spec 10.1).
- Temuan 3 (PR #47): respons delta member-cache memuat `removed` (tombstone). Full snapshot tidak memuat tombstone. Penerapannya di firmware belum ada.
- Temuan 4 (PR #46): status kartu dan member diperiksa ulang di dalam transaksi debit cashier dan vending.
- Temuan 5 (PR #48, firmware-common): load() antrean memakai validasi yang sama dengan enqueue(). Parsing angka aman dari overflow. Tes native 183 cek, ASan dan UBSan bersih.
- Temuan 6 (PR #49): reservasi stok vending dengan migrasi 0010. Stok tetap berkurang saat dispense berhasil (spec 9.4).

Belum dikerjakan dari audit:
- Uji concurrency pada database target untuk temuan 4 dan 6: dikerjakan. `tests/test_concurrency_prod.py` memakai `app.db.make_engine`, yaitu konfigurasi engine produksi. Tes menemukan bahwa transaksi produksi masih deferred: status yang dibaca di dalam transaksi debit bisa berubah di antara pembacaan dan penulisan. Perbaikan: `BEGIN IMMEDIATE` di setiap transaksi SQLite (lihat ASSUMPTIONS).
- Penerapan tombstone di firmware: `MemberCache::applyRemovals` (idempoten, entri yang lebih baru dari tombstone dipertahankan) dan `serializeState`/`restoreState` (versi dan entri disimpan bersama, dengan CRC per baris). Tes native 218 cek, ASan dan UBSan bersih. Glue ESP32 (NVS, HTTP, pemanggilan dari loop cashier/vending) belum ada.
- `SyncResponse.member_cache_removed` memuat tombstone untuk kartu member yang disentuh batch (dikerjakan: `batch_removals` di `app/services/cache_removals.py`). Tes: `tests/test_sync.py`.
- `pin_verifier`, `pin_salt`, dan `local_fail_count` ada di entri cache server (sync dan GET member-cache) dan di `CacheEntry` firmware. Lihat P18-e. Verifikasi PBKDF2 di perangkat belum ada.

## P18-e — Field PIN offline di entri cache (spec 10.1)

- Server: `pin_verifier` dan `pin_salt` (hex dari `cards.offline_verifier` dan `offline_salt`) ada di entri sync delta dan GET member-cache. Keduanya `null` jika kartu belum punya verifier. `local_fail_count` dikirim `0` sebagai nilai awal. Tes: `tests/test_sync.py`.
- Firmware-common: `CacheEntry` punya `pinVerifier` dan `pinSalt`. Keduanya ikut dalam persistensi (12 field per baris, CRC).
- Firmware-common: `upsert` mempertahankan `localFailCount` entri yang sudah ada. Delta dari server tidak lagi bisa mereset kunci PIN lokal. Hitungan direset hanya jika verifier atau salt berubah. Tes native 230 cek, ASan dan UBSan bersih.
- Verifikasi PBKDF2 sudah ada di `firmware-common` (`mgroup_pin_verifier`, lihat P18-f). Glue ESP32 yang memanggilnya belum ada.

## Daftar tertunda (dicatat setelah P18)

Audit ChatGPT sudah selesai. `docs/audit-chatgpt.txt` dikosongkan agar tidak menjadi duplikat pengecekan.

Firmware:
- Cashier menolak PIN offline untuk kartu tanpa verifier atau salt, apa pun hasil callback (lihat P18-g). Adaptor perangkat harus memberi `verifyCachedPin` sebagai callback. Jalur vending belum diuji dengan cara yang sama.
- Glue ESP32: NVS, adaptor HTTP, pemanggilan `applyRemovals` dan `restoreState` dari loop, state machine Cashier dan Vending, layar, NFC, keypad, portal provisioning, `platformio.ini`.
- `force_disconnect` dan `cache.invalidate` di firmware. `WS_PROTOCOL.md` belum ditulis.

Server dan WebUI:
- Keputusan: apakah route pembayaran cashier boleh dipanggil dari perangkat vending.
- Sinkronisasi offline belum mengurangi stok vending. `catalog.changed` via WS belum dikirim.
- Antrean bermasalah: penolakan tanpa member (UID tidak dikenal) dan alert belum menyertakan antrean ini.
- Tab Activity per perangkat, pencarian live HTMX, tampilan PIN "Terkunci" (saat ini hanya status `LOCKED`).
- Sinkronisasi di perangkat: riwayat `pending_sync_log` dan perbandingan versi per perangkat.

Pengujian dan infrastruktur:
- Build Docker dan `docker compose up` (daemon Docker tidak tersedia di lingkungan saat ini).
- Concurrency diuji pada konfigurasi produksi di lingkungan pengembangan, belum di mesin target.
- `ResourceWarning` tersisa 1. Akarnya belum ditemukan.
- Tes `test_shrinking_slots_is_blocked_while_slot_is_occupied` punya kegagalan intermiten yang belum direproduksi.
- Tes otomatis untuk binding end-to-end dan reconnect WS.

Spec dan dokumen:
- Revisi spec v1.3 untuk keputusan cek saldo online-only: dikerjakan (spec v1.4, bagian 6.6, 8, dan 17 baris 1).
- Screenshot WebUI per menu, diagram Mermaid state machine, dan BOM.

## P18-f — Verifikasi PIN offline (PBKDF2) di firmware-common

- `mgroup_pin_verifier`: SHA-256, HMAC-SHA256, dan PBKDF2-HMAC-SHA256 dalam C++ murni, plus `verifyOfflinePin(entry, pin)`.
- `verifyOfflinePin` menolak kartu tanpa verifier atau salt sebelum PIN diperiksa. Ini memenuhi aturan spec 10.1 bahwa pembayaran offline ditolak.
- Verifikasi: vektor FIPS 180-4 (SHA-256), RFC 4231-style (HMAC), RFC 7914 (PBKDF2), dan verifier yang dihitung `server/app/security/offline_pin.py` untuk PIN 4610 dan salt 00..0f. Native 243 cek lulus, ASan dan UBSan bersih.
- Belum: pemanggilan dari alur pembayaran cashier dan vending, dan glue ESP32. Kecepatan PBKDF2 20.000 iterasi di ESP32 belum diukur. Implementasi ini memakai vektor per HMAC, jadi belum tentu cepat di perangkat.

## P18-g — Aturan PIN offline dipaksakan di Cashier

- `CashierPay::offlinePath` menolak PIN untuk kartu tanpa verifier atau salt, apa pun hasil callback. Kegagalan seperti ini tidak dihitung sebagai PIN salah, jadi kartu tidak terkunci karenanya.
- `verifyCachedPin(cache, uid, pin)` (`mgroup_pin_verifier`) adalah callback yang disarankan untuk adaptor perangkat.
- Tes: 2 tes baru di `firmware-cashier`. Tes penolakan gagal (2 kegagalan) bila logika lama dikembalikan. Cashier 46 cek lulus, common 243 cek lulus, dengan ASan dan UBSan.
- Belum: jalur vending memakai aturan yang sama dan belum diuji. Glue ESP32 belum ada.

## P18-h — SAWarning distinct()

- `app/routers/admin_settings.py`: `select(distinct(AuditLog.action))` diganti `select(AuditLog.action).distinct()`. Suite penuh lulus, dan tidak ada lagi SAWarning distinct.

## Keputusan v1.6 (2026-12-08)

- Sensor foto Vending: satu unit untuk semua slot, opsional per perangkat (`has_drop_sensor`). Tidak terdeteksi dalam 3 detik = `failed` dan refund otomatis. Risiko diterima owner. Pin GPIO belum ditentukan. Trial and error, dapat dievaluasi ulang.
- Reboot saat `PENDING_DISPENSE`: refund otomatis 2 menit tetap berjalan.
- A-01: `/api/v1/payments` hanya untuk perangkat cashier (403 untuk vending). Spec v1.6 PR #67, perbaikan server di PR berikutnya.

## N-01 — Top-up terkunci (audit cashier)

- Tahap 1 (PR #74): layar kunci top-up menampilkan `txn_uuid` yang tertahan.
- Tahap 2 server (PR #75): tabel `topup_resets` (migrasi 0011). Reset ditolak jika UUID sudah di ledger. POST dengan UUID yang direset ditolak `TOPUP_UUID_VOIDED` tanpa kredit.
- Tahap 2 kirim dan ack (PR #76): `topup.reset` dikirim ke Cashier, ack mengubah status menjadi `ACKED`, reset dikirim ulang saat terhubung. Firmware membuka kunci hanya jika UUID cocok.
- Belum: tombol reset di WebUI (`admin/cashiers/detail.html`). Saat ini reset hanya lewat endpoint `POST /admin/cashiers/{id}/topup-reset`.
- Belum: uji fisik U-02 di perangkat (lihat `firmware/cashier/audit.txt`).
