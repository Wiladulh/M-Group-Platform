# Deployment

## Prasyarat

- Docker dan Docker Compose plugin.
- Port 8000 tersedia di host. Gunakan reverse proxy dengan HTTPS untuk akses dari luar jaringan lokal.

## Konfigurasi

File `server/.env` dibuat dari `server/.env.example`. Wajib diganti sebelum dipakai:

| Variabel | Keterangan |
|---|---|
| `ADMIN_USERNAME`, `ADMIN_PASSWORD` | Hanya dipakai saat seed pertama. Admin wajib mengganti password saat login pertama. |
| `DATA_KEY` | Base64 dari 32 byte acak. Mengenkripsi data sensitif (NIK). Jangan diganti setelah data terisi. |
| `PIN_PEPPER` | String acak panjang yang stabil. Dipakai untuk hash PIN member. |
| `SECURE_COOKIES` | `true` jika akses lewat HTTPS. |

Compose menimpa `DATABASE_URL` ke `sqlite:////app/server/data/mgroup.db` sehingga database berada di volume `./data`.

Generate nilai rahasia:

```bash
python -c "import secrets,base64;print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"   # DATA_KEY
python -c "import secrets;print(secrets.token_urlsafe(48))"                                          # PIN_PEPPER
```

## Menjalankan

```bash
cd server
docker compose up -d --build
docker compose logs -f mgroup
```

Saat start, container menjalankan `alembic upgrade head` lalu uvicorn. Health check memeriksa `/admin/login`.

## Backup

`tools/backup.sh` membuat salinan SQLite dengan perintah `.backup` dan menyalin media produk. Jalankan dari host saat server menyala. Simpan salinan di luar server.

## Reset password admin

Di host, dari dalam container:

```bash
docker compose exec mgroup python -m app.cli reset-admin-password
```

Perintah ini meminta password baru dan mencabut semua sesi admin.

## Catatan verifikasi

Dockerfile dan compose belum diuji dengan build image di lingkungan ini karena daemon Docker tidak tersedia. Validasi YAML sudah dilakukan. Build dan `up` harus diuji di host.
