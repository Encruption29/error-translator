# Roadmap — Error Translator

Tujuan akhir: CLI `err-translate` yang membaca error dari stdin/file, menyensor
rahasia, memotong log ke bagian relevan, dan menghasilkan penjelasan +
perbaikan dalam bahasa Indonesia.

Status: **v0.1.0 selesai** — semua fase di bawah sudah diimplementasikan dan
diuji dengan mock. Live smoke test belum dijalankan di mesin ini karena API key
belum diisi; jalankan `RUN_LIVE_TESTS=1 pytest tests/test_live.py` setelah key
tersedia.

## Non-goal (untuk versi awal)

- Tidak otomatis mengubah kode atau menjalankan perintah perbaikan.
- Tidak terhubung ke GitHub/issue tracker.
- Tidak butuh server/daemon.

## Fase 0 — Persiapan

- [x] `.venv`, `requirements.txt` (`google-genai`, `pytest`, `python-dotenv`).
- [x] `.gitignore`, `.env.example`.
- [x] Kerangka CLI `err-translate --help` tanpa API key.

**Selesai kalau:** `--help` menampilkan semua opsi dan exit code 0.

## Fase 1 — MVP CLI

- [x] Baca error dari stdin (jika tidak ada `--file`/`--cmd`).
- [x] Prompt: minta output bagian `Ringkasan`, `Penyebab`, `Perbaikan`, `Contoh`.
- [x] Cetak ke terminal dengan warna lembut (bisa dimatikan).
- [x] `--lang` default `id`.

**Selesai kalau:** `echo "TypeError: undefined is not a function" | err-translate`
menghasilkan penjelasan masuk akal. *(Diverifikasi dengan respons Gemini tiruan;
smoke test live menunggu API key.)*

## Fase 2 — Pembersih & ketahanan

- [x] `clean.py`: strip ANSI, normalisasi line ending, potong ke `--max-chars`.
- [x] Ambil bagian relevan: 40 baris terakhir + baris yang cocok pola error.
- [x] Sensor rahasia: token (`sk-`, `ghp_`, `AIza...`), `password=`, `Authorization:`.
- [x] Retry 429/5xx + pesan khusus limit harian.
- [x] Input kosong → pesan ramah.

**Selesai kalau:** log 5 MB + kode warna + token palsu disaring benar, tidak bocor
ke API, dan hasilnya tetap tepat.

## Fase 3 — Konteks tambahan

- [x] `--cmd "perintah yang dijalankan"` untuk konteks.
- [x] `--stack` untuk error tempelan manual.
- [x] `--json` output terstruktur (`summary`, `cause`, `steps[]`, `example`).
- [x] `--lang en` untuk penjelasan bahasa Inggris.

**Selesai kalau:** output JSON valid dan bisa dipakai skrip lain.

## Fase 4 — Pengalaman pemakaian

- [x] Dukungan konteks file: `--file-context src/app.ts` (beberapa baris sekitar error, opsional).
- [x] `--no-color`, `--quiet`, `--verbose`.
- [x] `--version`.

**Selesai kalau:** dipakai nyata untuk error Node/Python/build berulang lancar.
*(Belum diuji live karena API key belum diisi.)*

## Fase 5 — Uji & rilis

- [x] Unit test: `clean.py` (ANSI, sensor, potong), render, parser JSON.
- [x] Mock test untuk jalur API sukses/429/5xx.
- [x] Smoke test manual terdokumentasi (`tests/test_live.py`, README).
- [x] README final + contoh output; tag `v0.1.0`.

**Selesai kalau:** `pytest` hijau dan tidak ada rahasia yang lolos dari sensor
pada set contoh. *(85 passed, 1 skipped — live test.)*

## Push-ready ke GitHub (wajib sebelum push)

- [x] `.gitignore` mencakup `.env`, `.venv/`, `out/`, `__pycache__/`, `*.log`.
- [x] Hanya `.env.example` yang masuk repo; `.env` tidak pernah di-commit.
- [x] Contoh input/output di README memakai data fiktif/netral.
- [x] Unit test lulus tanpa network; live test di-skip kecuali `RUN_LIVE_TESTS=1`.
- [x] Jalankan checklist di `KEAMANAN-GITHUB.md` (scan API key & riwayat).

Catatan: `LICENSE` belum ditambahkan — pilih lisensi dulu sebelum repo
dipublikasikan (usulan: MIT).
