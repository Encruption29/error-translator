# Error Translator — `err-translate`

Terjemahkan pesan error yang bikin pusing — dari terminal, log, atau file — jadi
penjelasan yang gampang dicerna: **apa artinya, kenapa terjadi, dan cara
memperbaikinya**.

Dua cara pakai:

- **Web (coba online):** <https://error-translator-eight.vercel.app> — tempel
  error, baca hasil, salin atau unduh sebagai Markdown. Gratis, tanpa install.
- **CLI** — `err-translate` di terminal, dengan API key Gemini milikmu sendiri.

Status: **v0.1.0 CLI + versi web live** (Vite + Tailwind v4 + fungsi serverless
Vercel). Detail deploy web ada di bagian [Versi web](#versi-web).

## Versi web

Demo produksi: **<https://error-translator-eight.vercel.app>**

Kode web ada di `web/` (frontend) dan `api/translate.py` (serverless function
Vercel). Permintaan dari browser masuk ke `/api/translate`, dan `GEMINI_API_KEY`
hanya dibaca di server — tidak pernah dikirim ke browser.

Fitur web:

- Form dengan contoh siap pakai (Python, Node.js, Git, Docker), perintah
  opsional, bahasa penjelasan (`id`/`en`), dan mode model (Flash Lite / Flash).
- Validasi inline, status loading, pesan error ramah, salin semua, salin
  contoh, dan unduh `.md`.
- Pembersihan yang sama dengan CLI: sensor rahasia, samarkan path home, potong
  log panjang ke bagian relevan sebelum dikirim ke Gemini.
- Batas permintaan best-effort per IP (8/menit) dan harian (120/hari) yang
  disimpan di memori instance serverless. Tidak ada database atau riwayat.
- CSP ketat, font self-hosted, tanpa CDN, tanpa inline script/style.

### Jalankan lokal

Prasyarat: Python 3.11+ (di mesin ini 3.14), Node.js 20+ (di mesin ini v26,
ada di `~/node/bin`), dan `.env` berisi `GEMINI_API_KEY` seperti pada bagian
instalasi CLI.

```bash
# Build frontend sekali (atau setiap kali kode web berubah)
export PATH="$HOME/node/bin:$PATH"
npm --prefix web ci
npm --prefix web run build

# Jalankan server lokal: static web/dist + API /api/translate
.venv/bin/python scripts/web_server.py --port 8787
# buka http://127.0.0.1:8787
```

Untuk pengembangan UI dengan HMR Vite:

```bash
# Terminal 1 — backend/API di port 8787
.venv/bin/python scripts/web_server.py --port 8787

# Terminal 2 — Vite dev server, /api diproxy ke 8787
export PATH="$HOME/node/bin:$PATH"
npm --prefix web run dev
```

### Deploy ke Vercel

Repo sudah menyertakan `vercel.json` (build frontend ke `web/dist`, fungsi
`api/translate.py`, header keamanan) dan `.vercelignore` (`.env` tidak ikut
terunggah).

1. Import repo GitHub ini di Vercel, atau jalankan `npx vercel --prod` dari root
   repo.
2. Tambahkan environment variable `GEMINI_API_KEY` di Project Settings →
   Environment Variables (Production; tambahkan Preview bila perlu). Jangan
   pernah menaruh key di file yang di-commit.
3. Deploy. Vercel membangun frontend lewat `npm --prefix web ci && npm --prefix
   web run build` dan memasang dependensi Python dari `requirements.txt` untuk
   fungsi `api/translate.py`. Setelah mengubah environment variable di Vercel,
   deploy ulang agar nilai baru dipakai fungsi.

Catatan: `vercel link` membuat `.env.local` (berisi token OIDC Vercel) di mesin
lokal; file itu sudah di-gitignore dan di-`.vercelignore`.

Endpoint fungsi: `POST /api/translate` dengan body JSON
`{"error_text": "...", "command": "...", "lang": "id", "model": "..."}`.
Batasan: teks error maksimal 20.000 karakter, body maksimal 64 KB.

## Fitur CLI

- Input dari **pipa/stdin**, **file** (`--file`), atau teks langsung (`--stack`).
- Membersihkan kode warna ANSI, menyamarkan path home, dan **menyensor rahasia**
  (token/password/Authorization/API key) sebelum dikirim ke Gemini.
- Log besar dipotong ke bagian relevan: 40 baris terakhir + baris error,
  lalu dibatasi `--max-chars` (default 12.000).
- Penjelasan terstruktur: `summary`, `cause`, `steps[]`, `example`.
- Output teks berwarna lembut atau JSON (`--json`); bahasa Indonesia (`id`) atau
  Inggris (`en`).
- Konteks opsional: perintah yang dijalankan (`--cmd`, **tidak dieksekusi**) dan
  potongan file sumber di sekitar baris error (`--file-context`).
- Retry otomatis untuk 429/5xx, dengan pesan khusus bila kuota harian habis.
- Tidak butuh API key untuk `--help` / `--version`.

## Instalasi CLI

Prasyarat: Python 3.11+ (di mesin ini 3.14) dan API key Gemini gratis dari
<https://aistudio.google.com/apikey>.

```bash
cd ~/Projects/gemini-mini-tools/error-translator
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
```

Buat `.env` lokal (file ini **tidak** ikut ke GitHub):

```bash
cp .env.example .env
chmod 600 .env
# edit .env lalu isi GEMINI_API_KEY=...
```

`.env.example` hanya berisi nama variabel tanpa nilai. Key juga bisa diberikan
lewat environment: `export GEMINI_API_KEY=...` (environment menang atas `.env`).

## Cara pakai CLI

```bash
# Pipa langsung dari perintah yang gagal
npm run build 2>&1 | err-translate

# Dari file log
err-translate --file build.log

# Dengan konteks tambahan
err-translate --cmd "pnpm build" --stack "TypeError: x is not a function"

# Output ramah skrip (JSON)
err-translate --file error.log --json

# Sertakan potongan file sumber di sekitar baris error (opsional)
err-translate --file build.log --file-context src/app.ts
```

Jika `.venv` tidak diaktifkan, pakai `.venv/bin/err-translate`.

### Opsi

| Opsi | Keterangan |
|---|---|
| `--file PATH` | Baca error dari file (`-` = stdin). Tidak bisa digabung dengan `--stack`. |
| `--stack TEXT` | Teks error/stack trace langsung. |
| `--cmd TEXT` | Perintah asal error sebagai konteks; **tidak dijalankan**. |
| `--file-context PATH` | Sertakan potongan file di sekitar baris error (bisa diulang; isi file ikut dikirim ke Gemini, jadi periksa dulu). |
| `--model MODEL` | Model Gemini (default `gemini-3.5-flash-lite`; kualitas: `gemini-3.8-flash`). |
| `--json` | Keluarkan JSON (`summary`, `cause`, `steps`, `example`). |
| `--lang id\|en` | Bahasa penjelasan (default `id`). |
| `--no-color` | Matikan warna ANSI. |
| `--max-chars N` | Batas karakter log yang dikirim (default `12000`). |
| `-q`, `--quiet` | Sembunyikan pesan informasi di stderr. |
| `-v`, `--verbose` | Info tambahan (ukuran input, model, status potong) tanpa API key. |
| `--version` | Versi program. |

Tanpa `--file`/`--stack`, input dibaca dari stdin. Jika stdin adalah terminal
interaktif dan tidak ada input, alat menampilkan petunjuk dan keluar.

## Contoh output

Input fiktif: `TypeError: x is not a function` dari `npm run build`.

```text
Ringkasan : Build gagal karena fungsi 'x' dipanggil padahal nilainya bukan fungsi.
Penyebab  : Import memakai './foo', sedangkan file di folder src/ bernama 'Foo'
            (huruf besar-kecil berbeda di Linux).
Perbaikan :
  1. Cek nama file di folder src/.
  2. Samakan penulisan import dengan nama file sebenarnya.
Contoh    :
  import { x } from './Foo'
```

Dengan `--json`:

```json
{
  "summary": "Build gagal karena fungsi 'x' dipanggil padahal nilainya bukan fungsi.",
  "cause": "Import memakai './foo', sedangkan file di folder src/ bernama 'Foo'.",
  "steps": [
    "Cek nama file di folder src/.",
    "Samakan penulisan import dengan nama file sebenarnya."
  ],
  "example": "import { x } from './Foo'"
}
```

Semua contoh di README ini fiktif dan bebas data pribadi.

## Keamanan & privasi

- **API key tidak pernah masuk repo.** Hanya dibaca dari `GEMINI_API_KEY`
  (environment atau `.env` yang di-gitignore, mode `600`). Tidak ada opsi
  `--api-key`, dan key tidak dicetak di log/pesan error.
- **Sensor rahasia otomatis** sebelum data dikirim: pola API key Google/AWS/
  GitHub/OpenAI/Slack/Stripe, JWT, `Authorization:`/`Bearer`, `Cookie:`, URL
  berisi password, query `token=`, private key block, dan assignment
  `password=`, `token=`, `api_key=`, dll. Path `/home/<user>` disamarkan
  menjadi `~`.
- **Filter berlapis:** pembersihan dilakukan di CLI dan diulang di batas
  pemanggilan API (`gemini.py`).
- **Free tier Gemini:** input/output dapat dipakai Google untuk meningkatkan
  produk dan bisa dibaca reviewer manusia. **Jangan kirim data pribadi,
  rahasia, atau data pelanggan.** Sensor otomatis bukan jaminan sempurna —
  periksa log dulu.
- `--cmd` hanya konteks dan tidak pernah dijalankan. Alat ini tidak otomatis
  mengubah kode.
- `--file-context` membaca file yang kamu tunjuk dan mengirim potongannya
  (setelah disensor) ke Gemini; jangan pakai untuk file yang sangat rahasia.
- **Versi web:** `GEMINI_API_KEY` hanya ada di environment server (Vercel) atau
  `.env` lokal; browser tidak pernah menerimanya. Server menerapkan validasi
  ukuran, pembersihan ulang, batas per IP/harian, dan tidak mencatat isi error.
  Tidak ada penyimpanan input pengguna.
- Detail aturan repo: [`KEAMANAN-GITHUB.md`](KEAMANAN-GITHUB.md).

### Batas teknis

- File input maksimal 20 MB; file konteks maksimal 2 MB per file.
- Teks yang dikirim ke Gemini dibatasi `--max-chars` (default 12.000 karakter);
  baris sangat panjang dipotong 2.000 karakter; konteks file total maksimal
  6.000 karakter.
- Retry: maksimal 3 percobaan untuk 429 (bukan kuota harian) dan 5xx, dengan
  backoff eksponensial dan menghormati header `Retry-After`.
- Exit code: `0` sukses, `1` error API/format, `2` input/konfigurasi (termasuk
  API key belum diisi), `130` dibatalkan.

## Test

```bash
pytest
```

Unit test memakai respons Gemini tiruan (mock) dan **tidak butuh network/API
key**. Itu mencakup test CLI, pembersih, serta backend web
(`tests/test_web.py`: validasi, sensor ulang, rate limit, pemetaan error, dan
adapter HTTP). Live smoke test hanya jalan jika diminta eksplisit dan key
tersedia:

```bash
RUN_LIVE_TESTS=1 pytest tests/test_live.py
```

Jangan menaruh API key di CI; CI cukup menjalankan `pytest` biasa.

## Struktur proyek

```text
error-translator/
├── README.md
├── ROADMAP.md
├── requirements.txt
├── pyproject.toml
├── vercel.json
├── .vercelignore
├── .env.example
├── api/
│   └── translate.py  # serverless function Vercel (POST /api/translate)
├── scripts/
│   └── web_server.py # server lokal: web/dist + API
├── src/err_translate/
│   ├── cli.py        # argumen, input, alur utama
│   ├── clean.py      # ANSI, path, sensor rahasia, potong log
│   ├── context.py    # potongan file sumber opsional
│   ├── gemini.py     # klien, retry, pemetaan error
│   ├── prompts.py    # prompt + skema Explanation
│   ├── render.py     # parser JSON + output teks/JSON
│   └── web.py        # validasi web, rate limit, handler HTTP
├── web/
│   ├── index.html    # antarmuka web
│   ├── vite.config.js
│   ├── public/favicon.svg
│   └── src/{main.js,style.css}
└── tests/
```

## Model & kuota

- Default `gemini-3.5-flash-lite` — free tier sekitar 15 req/menit, 500/hari.
- `gemini-3.8-flash` untuk error rumit via `--model` — free tier sekitar
  5 req/menit, 20/hari.
- Satu error = satu request; kuota dapat berubah, cek
  <https://aistudio.google.com/rate-limit>. Reset kuota harian sekitar 15:00 WIB.
- Jika kuota harian habis, alat memberi pesan jelas dan tidak membuang sisa
  percobaan.
- Di versi web, pengunjung memakai kuota demo milik proyek (bukan key pribadi
  masing-masing), jadi ada batas per IP dan batas harian. Limit ini best-effort
  karena disimpan per instance serverless; untuk pemakaian intensif, jalankan
  CLI dengan API key sendiri.

## Lisensi

Dirilis di bawah [MIT License](LICENSE) © 2026 Raihan Andriyas Prama.

Lihat [`ROADMAP.md`](ROADMAP.md) untuk rencana dan status fase.
