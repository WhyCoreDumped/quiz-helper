"""Standalone CLI script to pre-convert and index course materials before asking questions."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from quiz_helper.cli.ask import ENV_PATH, MATERIALS_DIR_PATH, load_env_file, resolve_materials_dir
from quiz_helper.pipeline.index import extracted_dir_for_dir, sync_index


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Konwertuje materiały (PDF, PPTX, MD, TXT) do zoptymalizowanego indeksu przed pierwszym pytaniem."
    )
    parser.add_argument(
        "folder",
        nargs="?",
        help="Opcjonalna ścieżka do folderu z materiałami (zapisze ją jako aktywną).",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="Wymuś ponowne przetworzenie wszystkich plików od zera.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_env_file(ENV_PATH)
    args = parse_args(argv if argv is not None else sys.argv[1:])

    if args.folder:
        target = Path(args.folder).expanduser().resolve()
        if not target.is_dir():
            print(f"Błąd: folder nie istnieje: {target}", file=sys.stderr)
            return 1
        MATERIALS_DIR_PATH.write_text(str(target), encoding="utf-8")
    else:
        target = resolve_materials_dir()
        if target is None:
            print(
                "Brak wybranego folderu materiałów. Podaj ścieżkę jako argument albo wybierz folder w menu barze.",
                file=sys.stderr,
            )
            return 1

    print(f"Przygotowanie materiałów z: {target}")
    t0 = time.perf_counter()

    def on_progress(idx: int, total: int, path: Path) -> None:
        print(f"  [{idx}/{total}] Przetwarzam: {path.relative_to(target)}")

    db_path, stats = sync_index(
        target,
        force_rebuild=args.rebuild,
        on_progress=on_progress,
    )
    elapsed = time.perf_counter() - t0
    md_dir = extracted_dir_for_dir(target)

    print(
        f"Gotowe w {elapsed:.2f}s | plików: {stats.total_files} "
        f"(zaktualizowano: {stats.updated_files}) | fragmentów: {stats.total_chunks}"
    )
    print(f"Indeks SQLite: {db_path}")
    print(f"Czyste pliki Markdown: {md_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
