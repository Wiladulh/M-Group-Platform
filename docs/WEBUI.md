# WebUI admin

Sumber: spec §14. WebUI dirender di server (Jinja2 + HTMX + Alpine.js) dengan Tailwind. Semua halaman `/admin/*` membutuhkan sesi cookie, kecuali login. Tidak ada token API untuk admin.

## Hak akses

Hanya ada satu akun admin. Tidak ada peran, staf, atau akun operator. Operator hanya identitas dan PIN 6 digit di keypad Cashier. Admin dapat melakukan semua fungsi di bawah ini.

## Peta menu

| Menu | Halaman | Isi |
|---|---|---|
| Dashboard | `/admin` | Enam kartu ringkasan, empat grafik (7 atau 30 hari), Most Used Vending, Recent Activity, status perangkat, alert |
| Member | `/admin/members` | Daftar, detail, edit, pasang atau ganti kartu, suspend, saldo, lihat NIK |
| Top Up | `/admin/topups` | Daftar, detail, top-up baru, reversal |
| Transactions | `/admin/transactions` | Ledger dengan filter, detail, ekspor CSV dan XLSX |
| Cashier | `/admin/cashiers` | Daftar perangkat, detail (riwayat komunikasi, top-up, reset top-up terkunci), operator |
| Vending | `/admin/vendings` | Daftar mesin, detail, produk, slot, stok, gambar produk |
| Reports | `/admin/reports` | Laporan dengan filter periode, ekspor, shortfall, uptime |
| Settings | `/admin/settings` | Profil dan password, sesi, informasi sistem, parameter, audit log |

Di luar sidebar: login (`/admin/login`) dan logout (`POST /admin/logout`).

## Dashboard

- Kartu diperbarui tiap 30 detik. Status perangkat diperbarui tiap 10 detik. Keduanya lewat HTMX.
- Grafik memakai Chart.js lokal (`/static/vendor/chart.umd.js`). Hari tanpa data bernilai 0.
- Online berarti WebSocket terhubung dan ping terakhir ≤ 30 detik.
- Alert hanya tampil jika jumlahnya lebih dari 0.

## Screenshot

Screenshot per menu pada 1280 dan 390 px (spec §15) belum diambil. Dashboard sudah diverifikasi secara visual pada 1280 px dengan data seed. Pengambilan screenshot untuk semua menu dan viewport 390 px masih perlu dikerjakan dengan Playwright.

## Berkas kredensial (P-01)

Setelah registrasi Cashier atau Vending, dan setelah Rotate Key, halaman Device Key menampilkan tombol **Unduh berkas konfigurasi** (`mgroup-<device_id>.json`). Berkas dibuat di browser dari Device Key yang baru ditampilkan. Server tidak menyimpan atau mencatat isi berkas, sehingga berkas tidak bisa dibuat ulang: jika hilang, lakukan Rotate Key. Alamat di berkas diambil dari `PUBLIC_SERVER_URL` (kosong = alamat WebUI yang dibuka).
