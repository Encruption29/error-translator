"""Antarmuka command line `err-translate`."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from . import __version__
from .clean import prepare_error, redact_secrets, sanitize_inline
from .context import collect_file_contexts
from .gemini import (
    MissingAPIKeyError,
    TranslationError,
    explain_error,
)
from .prompts import DEFAULT_MODEL, QUALITY_MODEL, SUPPORTED_LANGS
from .render import render_json, render_text

MAX_INPUT_FILE_BYTES = 20 * 1024 * 1024
PROJECT_ROOT = Path(__file__).resolve().parents[2]

EPILOG = f"""\
contoh:
  npm run build 2>&1 | err-translate
  err-translate --file build.log
  err-translate --cmd "pnpm build" --stack "TypeError: x is not a function"
  err-translate --file error.log --json

Model default: {DEFAULT_MODEL} (free tier). Model kualitas: {QUALITY_MODEL}.
API key dibaca dari GEMINI_API_KEY (environment atau .env lokal).
"""


class InputError(Exception):
    """Input pengguna tidak valid; pesan aman ditampilkan."""


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("harus berupa bilangan bulat") from exc
    if number <= 0:
        raise argparse.ArgumentTypeError("harus lebih dari 0")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="err-translate",
        description=(
            "Terjemahkan pesan error dari terminal/log menjadi ringkasan, "
            "penyebab, dan langkah perbaikan."
        ),
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--file", metavar="PATH", help="baca pesan error dari file ('-' = stdin)"
    )
    source.add_argument(
        "--stack",
        metavar="TEXT",
        help="teks error/stack trace langsung (tanpa membaca stdin/file)",
    )
    parser.add_argument(
        "--cmd",
        metavar="TEXT",
        help="perintah yang dijalankan sebagai konteks (TIDAK dijalankan)",
    )
    parser.add_argument(
        "--file-context",
        action="append",
        default=[],
        metavar="PATH",
        help="sertakan potongan file sumber di sekitar baris error (bisa diulang)",
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"model Gemini (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--json", action="store_true", help="keluarkan hasil sebagai JSON"
    )
    parser.add_argument(
        "--no-color", action="store_true", help="matikan warna ANSI"
    )
    parser.add_argument(
        "--lang",
        choices=SUPPORTED_LANGS,
        default="id",
        help="bahasa penjelasan (default: id)",
    )
    parser.add_argument(
        "--max-chars",
        type=_positive_int,
        default=12000,
        metavar="N",
        help="batas karakter log yang dikirim ke Gemini (default: 12000)",
    )
    parser.add_argument(
        "-q", "--quiet", action="store_true", help="sembunyikan pesan informasi"
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="tampilkan info tambahan (tanpa membocorkan API key)",
    )
    return parser


def _load_env() -> None:
    # Environment asli selalu menang; .env hanya mengisi yang belum ada.
    cwd = Path.cwd()
    load_dotenv(cwd / ".env", override=False)
    project_root = PROJECT_ROOT
    if project_root != cwd:
        load_dotenv(project_root / ".env", override=False)


def _info(args: argparse.Namespace, message: str) -> None:
    if not args.quiet:
        print(message, file=sys.stderr)


def _fail(message: str) -> None:
    print(f"[x] {message}", file=sys.stderr)


def _read_text_file(path_str: str) -> str:
    if path_str == "-":
        return sys.stdin.read()
    path = Path(path_str).expanduser()
    try:
        if not path.exists():
            raise InputError(f"file tidak ditemukan: {path_str}")
        if path.is_dir():
            raise InputError(f"path adalah folder, bukan file: {path_str}")
        if path.stat().st_size > MAX_INPUT_FILE_BYTES:
            raise InputError("file terlalu besar (maksimal 20 MB)")
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise InputError(
            f"gagal membaca file {path_str}: {exc.strerror or exc}"
        ) from exc


def _read_error_input(args: argparse.Namespace) -> str:
    if args.stack is not None:
        return args.stack
    if args.file is not None:
        return _read_text_file(args.file)
    if sys.stdin.isatty():
        raise InputError(
            "Tidak ada input error. Berikan lewat pipa, --file, atau --stack. "
            "Lihat --help untuk contoh."
        )
    return sys.stdin.read()


def _use_color(args: argparse.Namespace) -> bool:
    if args.no_color or args.json or os.environ.get("NO_COLOR"):
        return False
    return bool(getattr(sys.stdout, "isatty", lambda: False)())


def _safe_internal_detail(exc: BaseException) -> str:
    detail, _ = redact_secrets(str(exc))
    detail = " ".join(detail.split())
    return f"{type(exc).__name__}: {detail[:300]}"


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        raw = _read_error_input(args)
        if not raw or not raw.strip():
            raise InputError("Input error kosong. Berikan teks error lewat pipa/file.")
        prepared = prepare_error(raw, max_chars=args.max_chars)
        if not prepared.text.strip():
            raise InputError("Input error kosong setelah dibersihkan.")

        redactions = prepared.redactions
        command: str | None = None
        if args.cmd:
            command, count = sanitize_inline(args.cmd, max_chars=1000)
            redactions += count

        bundle = collect_file_contexts(args.file_context, prepared.text)
        redactions += bundle.redactions
        for warning in bundle.warnings:
            _info(args, f"[!] {warning}")
    except InputError as exc:
        _fail(str(exc))
        return 2

    if redactions:
        _info(
            args,
            f"[!] {redactions} rahasia disensor sebelum dikirim ke Gemini.",
        )
    if args.verbose:
        _info(
            args,
            f"[i] model={args.model} input_asli={prepared.original_chars} char "
            f"terkirim={len(prepared.text)} char terpotong={prepared.truncated} "
            f"konteks_file={len(bundle.contexts)}",
        )
    _info(
        args,
        "[i] Free tier Gemini: data yang dikirim dapat dipakai Google dan "
        "dibaca reviewer. Jangan kirim data pribadi/rahasia.",
    )

    _load_env()
    try:
        explanation = explain_error(
            prepared.text,
            lang=args.lang,
            model=args.model,
            command=command or None,
            file_contexts=bundle.contexts or None,
        )
    except MissingAPIKeyError as exc:
        _fail(str(exc))
        return 2
    except TranslationError as exc:
        _fail(str(exc))
        return 1
    except KeyboardInterrupt:
        _fail("Dibatalkan.")
        return 130
    except Exception as exc:  # noqa: BLE001
        if args.verbose:
            _fail(f"Kesalahan internal: {_safe_internal_detail(exc)}")
        else:
            _fail("Terjadi kesalahan tak terduga. Jalankan dengan --verbose untuk detail.")
        return 1

    try:
        if args.json:
            print(render_json(explanation))
        else:
            print(render_text(explanation, lang=args.lang, color=_use_color(args)))
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
