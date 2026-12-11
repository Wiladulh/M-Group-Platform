# M-Group Platform

Sistem member prepaid berbasis NFC untuk M-Group. Terdiri dari server FastAPI dengan WebUI admin, firmware Cashier (ESP32-WROOM-32), dan firmware Vending (ESP32-S3). Spesifikasi lengkap ada di `m-group-platform-spec.md` (v1.3).

## Status

- Server: fitur inti selesai, termasuk ledger, pembayaran, top-up, sinkronisasi offline, binding kartu, WebUI admin, dashboard, laporan, dan identitas perangkat (MAC chip).
- Firmware Cashier dan Vending: belum dibangun di repo ini. Lihat `docs/PROGRESS.md`.

## Arsitektur

```mermaid
flowchart LR
  subgraph Devices
    C[Cashier ESP32-WROOM-32]
    V[Vending ESP32-S3]
  end
  subgraph Server[Server FastAPI]
    REST[/REST /api/v1/]
    WS[/WS /ws/device/]
    ADMIN[WebUI /admin Jinja2 + HTMX]
    LEDGER[(Ledger SQLite WAL)]
  end
  Admin((Admin browser))
  C -- REST sync, payment --> REST
  V -- REST sync, payment --> REST
  C <-- WebSocket --> WS
  V <-- WebSocket --> WS
  Admin --> ADMIN
  REST --> LEDGER
  WS --> LEDGER
  ADMIN --> LEDGER
```

Detail diagram alur (Pay, Binding, Offline sync, allowance) ada di `docs/ARCHITECTURE.md`.

## Quick start (server)

Jalankan dari folder `server/`:

```bash
cp .env.example .env          # ganti semua nilai rahasia sebelum dipakai
docker compose up -d
```

Buka `http://<host>:8000/admin/login`. Login pertama memaksa penggantian password. Detail deployment, backup, dan reset password ada di `docs/DEPLOY.md`.

Pengembangan lokal tanpa Docker:

```bash
cd server
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload
```

## Provisioning perangkat

1. Admin membuat perangkat di WebUI (`/admin/cashiers/new` atau `/admin/vendings/new`). Device key ditampilkan satu kali.
2. Firmware baru tanpa konfigurasi membuka WiFi AP `MGROUP-CASHIER-XXXX` atau `MGROUP-VENDING-XXXX` dengan Setup Code di layar. Setup Code menjadi password AP.
3. Masukkan WiFi, alamat server, dan device key lewat portal provisioning. Cara tercepat: unduh berkas `mgroup-<device_id>.json` dari halaman Device Key, lalu unggah di `http://192.168.4.1/berkas` (P-01). Alamat server bisa diganti di `/alamat` dan hanya tersimpan setelah Test Connection berhasil.
   - Perangkat yang sudah terkonfigurasi: tahan `D` + `*` 5 detik di layar utama, masukkan Kode Setup 8 digit. Portal terbuka 10 menit. Kode Setup yang hilang hanya bisa dipulihkan dengan menghapus flash lewat USB. Perangkat lama (tanpa kode) menampilkan Kode Setup baru sekali saat boot.
   - Alamat server di berkas diambil dari `PUBLIC_SERVER_URL` (kosong = alamat WebUI yang dibuka). Isi dengan domain tetap di produksi. Alamat cadangan: `PUBLIC_SERVER_URL_FALLBACK`.
4. Setelah perangkat terhubung, heartbeat pertama mengikat MAC chip sebagai identitas fisik perangkat.

Detail perangkat keras ada di `docs/HARDWARE.md`.

## Dokumentasi

| Dokumen | Isi |
|---|---|
| `m-group-platform-spec.md` | Spesifikasi produk (sumber kebenaran) |
| `docs/ARCHITECTURE.md` | Diagram alur dan state machine |
| `docs/API.md`, `docs/WS_PROTOCOL.md` | Kontrak REST dan WebSocket |
| `docs/DB_SCHEMA.md` | Skema database |
| `docs/WEBUI.md` | Peta halaman dan hak akses WebUI |
| `docs/HARDWARE.md` | Pin, wiring, dan BOM |
| `docs/DEPLOY.md` | Deployment, konfigurasi, backup |
| `docs/SECURITY.md` | Model ancaman dan risiko yang diterima |
| `docs/ASSUMPTIONS.md`, `docs/PROGRESS.md` | Asumsi dan catatan progres |

## Tools

- `tools/seed_data.py`: data pengembangan (admin, dua vending, satu cashier, produk, member).
- `tools/device_simulator.py`: simulator Cashier dan Vending untuk uji tanpa perangkat keras.
- `tools/backup.sh`: backup SQLite dengan `.backup` dan salinan media.
