# P-01: Berkas kredensial dan ganti alamat server

Status: **DISETUJUI** (K1 sampai K3) dan **DIIMPLEMENTASI SEBAGIAN**: server,
firmware-common, portal Cashier. Sisa pekerjaan ada di `firmware/cashier/audit.txt`
(P-01 lanjutan, P-02, P-03). Spec 6.8 dan 9.7 sudah diperbarui.

Dokumen ini adalah addendum untuk bagian 6.8 (Provisioning dan Local Setup
Portal) dan 9.7 (Vending Provisioning) di spec.

---

## 1. Latar belakang

Spec v1.6 mengatur provisioning dengan mengetik manual di portal perangkat:
Device ID, Device Key, dan alamat server. Untuk Cashier, Root CA ikut
diketik. Ini masih bisa dipakai untuk satu-dua perangkat, tetapi menjadi
rawan salah ketik dan lambat ketika banyak Cashier dan Vending dipasang
bertahap.

Dua kebutuhan baru:
- Server menghasilkan berkas kredensial yang bisa diunduh, lalu diunggah ke
  perangkat.
- Alamat server bisa berubah (VPS, tunnel, IP lain). Perangkat perlu bisa
  diubah alamatnya, termasuk port.

## 2. Usulan

### A. Server (WebUI)

A1. Setelah registrasi Cashier atau Vending, dan setelah Rotate Key, halaman
    hasil menampilkan tombol **Unduh berkas konfigurasi** di samping Device
    Key yang sudah ada.

A2. Isi berkas (JSON):

    {
      "schema_version": 1,
      "device_type": "cashier",
      "device_id": "CSH-001",
      "device_key": "<32 byte, base64url>",
      "server_url": "https://api.contoh.com",
      "server_url_fallback": "http://192.168.1.10:8000",
      "created_at": "2026-12-10T12:00:00Z"
    }

    Nama berkas: `mgroup-CSH-001.json`.

A3. Berkas dibuat saat kunci dibuat dan tidak disimpan server. Server hanya
    menyimpan hash kunci (sesuai spec), jadi berkas tidak bisa dibuat ulang.
    Jika berkas hilang, admin melakukan Rotate Key.

A4. Berkas tidak dicatat di log dan tidak muncul di halaman lain setelah
    halaman hasil ditutup.

### B. Portal lokal perangkat

B1. Portal punya form **Unggah berkas konfigurasi** (upload file). Form ini
    berada di belakang login Setup Code seperti portal lainnya.

B2. Validasi sebelum disimpan:
    - `schema_version` = 1;
    - `device_type` sesuai firmware (`cashier` atau `vending`);
    - `device_id` sesuai format (`CSH-nnn` atau `VND-nnn`);
    - `device_key` sesuai panjang yang diharapkan;
    - `server_url` diawali `http://` atau `https://`.
    Jika salah satu gagal, portal menampilkan alasan spesifik dan tidak
    menyimpan apa pun.

B3. Setelah sukses, isi disimpan ke `config.json` seperti pengisian manual.
    Device Key tidak pernah ditampilkan lagi (sesuai spec 6.8). Perangkat
    lalu restart.

B4. Disarankan, bukan wajib: operator menghapus berkas dari komputer setelah
    unggah berhasil.

### C. Ganti alamat server (URL, IP, port)

C1. Perubahan alamat tetap lewat **Setup Code** (spec 6.8, bagian
    re-entering setup). Tidak ada form terbuka.

    Alasan: siapa pun yang berada di WiFi yang sama bisa mengarahkan
    perangkat ke server palsu. Setelah itu perangkat mengirim Device Key
    ke server tersebut.

C2. Port ditulis langsung di `server_url`, misalnya `http://10.0.0.5:8000`.

C3. Tombol Test Connection wajib sukses sebelum Save.

C4. Disarankan memakai domain tetap (misalnya `api.contoh.com`), bukan IP
    atau URL tunnel yang sering berubah. Dengan domain tetap, perubahan
    alamat jarang terjadi.

### D. Generate mesin

D1. Tetap dua halaman terpisah (Cashier dan Vending), sesuai spec. Tidak
    ada perubahan.

### E. Tracking

E1. Tidak ada perubahan. Halaman detail Cashier dan Vending, riwayat
    transaksi, dan produk sudah dicakup spec.

---

## 3. Keputusan yang perlu disetujui

| ID | Pertanyaan | Usulan | Alasan |
|---|---|---|---|
| K1 | Berkas JSON biasa atau dienkripsi? | JSON biasa | Berkas dibuat sebelum perangkat disetup. Belum ada rahasia di perangkat yang bisa dipakai untuk enkripsi. Risiko: berkas yang bocor berisi Device Key, jadi A4 dan B4 penting. |
| K2 | Ganti alamat lewat Setup Code atau form terbuka? | Setup Code | Mencegah pengalihan ke server palsu. |
| K3 | Vending ikut desain ini? | Ya | Mekanismenya sama. Uji ditunda sampai firmware Vending ada. |

## 4. Pekerjaan setelah disetujui

- **Server:** tombol unduhan di halaman hasil registrasi dan Rotate Key;
  pembuatan isi berkas; tes bahwa berkas tidak disimpan server.
- **Firmware-common (provisioning):** parser dan validasi berkas; tes host
  untuk berkas valid dan tidak valid.
- **Firmware Cashier dan Vending:** form unggah di portal; form ganti
  alamat server dengan Test Connection; Setup Code tetap berlaku.
- **Dokumen:** perbarui spec 6.8 dan 9.7, `docs/API.md`, dan
  `docs/WEBUI.md`.

## 5. Pengujian yang diusulkan

1. Berkas valid diunggah: perangkat tersambung tanpa mengetik apa pun.
2. Berkas dengan `device_type` yang salah ditolak.
3. Berkas dengan `device_id` yang salah format ditolak.
4. Berkas dengan `server_url` tanpa `http://` atau `https://` ditolak.
5. Ganti alamat dengan Test Connection gagal: perubahan tidak tersimpan.
6. Ganti alamat tanpa Setup Code: ditolak.
7. Ganti alamat ke domain tetap, lalu perangkat tersambung.
