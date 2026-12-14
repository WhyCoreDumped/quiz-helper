"""Local SQLite FTS5 indexer & Tesseract OCR searcher for course materials."""

from __future__ import annotations

import hashlib
import re
import shutil
import sqlite3
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / ".cache"
SUPPORTED_EXTS = {".pdf", ".pptx", ".md", ".txt", ".doc", ".docx"}

STOPWORDS = {
    "aby", "ale", "albo", "ani", "bez", "będzie", "być", "co", "czy", "dla",
    "do", "gdzie", "gdy", "go", "ich", "ile", "jak", "jaka", "jaki", "jakie",
    "jest", "jeszcze", "jeśli", "już", "kiedy", "kto", "który", "która",
    "które", "których", "lub", "ma", "mają", "mamy", "między", "może", "można",
    "na", "nad", "nie", "nim", "od", "oraz", "po", "pod", "ponieważ", "powinniśmy",
    "przez", "przy", "się", "są", "tak", "te", "ten", "też", "to", "tym",
    "w", "we", "według", "więc", "wśród", "z", "za", "ze", "żeby",
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "what", "which", "when", "where", "how", "can", "should", "not", "into",
    "edit", "file", "view", "tools", "help", "show", "answer", "more", "anki",
    "again", "hard", "good", "easy", "user",
}


@dataclass
class MaterialHit:
    file_path: Path
    page_num: int | None
    source_label: str
    content: str
    score: float


@dataclass
class IndexStats:
    total_files: int
    updated_files: int
    total_chunks: int


def _tesseract_lang() -> str:
    """Return available Tesseract language pack preference (pol+eng -> eng)."""
    proc = subprocess.run(
        ["tesseract", "--list-langs"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        langs = {line.strip() for line in proc.stdout.splitlines()[1:] if line.strip()}
        preferred = [lang for lang in ("pol", "eng") if lang in langs]
        if preferred:
            return "+".join(preferred)
    return "eng"


def _run_tesseract_ocr(png_bytes: bytes) -> str:
    if shutil.which("tesseract") is None:
        raise RuntimeError(
            "Brak programu 'tesseract'. Zainstaluj: sudo apt install tesseract-ocr tesseract-ocr-pol"
        )
    proc = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", _tesseract_lang()],
        input=png_bytes,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Tesseract OCR failed: {err}")
    return proc.stdout.decode("utf-8", errors="replace").strip()


def ocr_image_bytes(data: bytes) -> str:
    """Run Tesseract OCR on raw image bytes (PNG/JPG)."""
    import io

    from PIL import Image

    with Image.open(io.BytesIO(data)) as img:
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="PNG")
        return _run_tesseract_ocr(buf.getvalue())


def ocr_image_path(image_path: Path) -> str:
    """Run Tesseract OCR on an image file path."""
    import io

    from PIL import Image

    with Image.open(image_path) as img:
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="PNG")
        return _run_tesseract_ocr(buf.getvalue())


def _split_long_text(text: str, max_chars: int = 1600, overlap: int = 150) -> list[str]:
    clean = re.sub(r"\n{3,}", "\n\n", text.strip())
    if not clean:
        return []
    if len(clean) <= max_chars:
        return [clean]

    chunks: list[str] = []
    start = 0
    while start < len(clean):
        end = min(len(clean), start + max_chars)
        if end < len(clean):
            break_pos = clean.rfind("\n", start + max_chars // 2, end)
            if break_pos > start:
                end = break_pos
        chunk = clean[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(clean):
            break
        start = max(start + 1, end - overlap)
    return chunks


def _extract_pdf_chunks(path: Path, rel_path: str) -> list[tuple[int | None, str, str]]:
    import pymupdf

    results: list[tuple[int | None, str, str]] = []
    with pymupdf.open(path) as doc:
        for idx, page in enumerate(doc, start=1):
            text = page.get_text("text").strip()
            if len(text) < 20 and page.get_images():
                try:
                    pix = page.get_pixmap(dpi=150)
                    text = ocr_image_bytes(pix.tobytes("png"))
                except Exception:
                    pass
            if not text:
                continue
            parts = _split_long_text(text)
            for p_idx, part in enumerate(parts, start=1):
                suffix = f", cz. {p_idx}" if len(parts) > 1 else ""
                results.append((idx, f"{rel_path} (str. {idx}{suffix})", part))
    return results


def _iter_shape_text(shape) -> list[str]:
    lines: list[str] = []
    if getattr(shape, "has_text_frame", False):
        txt = shape.text_frame.text.strip()
        if txt:
            lines.append(txt)
    if getattr(shape, "has_table", False):
        for row in shape.table.rows:
            row_txt = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
            if row_txt:
                lines.append(row_txt)
    if hasattr(shape, "shapes"):
        for sub in shape.shapes:
            lines.extend(_iter_shape_text(sub))
    return lines


def _extract_pptx_chunks(path: Path, rel_path: str) -> list[tuple[int | None, str, str]]:
    from pptx import Presentation

    results: list[tuple[int | None, str, str]] = []
    prs = Presentation(str(path))
    for idx, slide in enumerate(prs.slides, start=1):
        lines: list[str] = []
        for shape in slide.shapes:
            lines.extend(_iter_shape_text(shape))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                lines.append(f"[Notatki] {notes}")
        text = "\n".join(lines).strip()
        if not text:
            continue
        parts = _split_long_text(text)
        for p_idx, part in enumerate(parts, start=1):
            suffix = f", cz. {p_idx}" if len(parts) > 1 else ""
            results.append((idx, f"{rel_path} (slajd {idx}{suffix})", part))
    return results


def _extract_docx_text(path: Path) -> str:
    from docx import Document

    doc = Document(str(path))
    lines: list[str] = []
    for para in doc.paragraphs:
        txt = para.text.strip()
        if txt:
            lines.append(txt)
    for table in doc.tables:
        for row in table.rows:
            row_txt = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
            if row_txt:
                lines.append(row_txt)
    return "\n".join(lines).strip()


def _extract_legacy_doc_text(path: Path) -> str:
    for tool in ("antiword", "catdoc"):
        tool_bin = shutil.which(tool)
        if tool_bin:
            proc = subprocess.run(
                [tool_bin, str(path)],
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()

    soffice = shutil.which("libreoffice") or shutil.which("soffice")
    if soffice:
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            proc = subprocess.run(
                [soffice, "--headless", "--convert-to", "txt:Text", "--outdir", tmpdir, str(path)],
                capture_output=True,
                text=True,
                check=False,
            )
            txt_path = Path(tmpdir) / f"{path.stem}.txt"
            if proc.returncode == 0 and txt_path.is_file():
                return txt_path.read_text(encoding="utf-8", errors="replace").strip()
    return ""


def _extract_doc_chunks(path: Path, rel_path: str) -> list[tuple[int | None, str, str]]:
    if path.suffix.lower() == ".docx":
        try:
            raw = _extract_docx_text(path)
        except Exception:
            raw = ""
    else:
        raw = _extract_legacy_doc_text(path)
    if not raw:
        return []
    parts = _split_long_text(raw)
    if len(parts) == 1:
        return [(None, rel_path, parts[0])]
    return [(None, f"{rel_path} (cz. {idx})", part) for idx, part in enumerate(parts, start=1)]


def _extract_text_chunks(path: Path, rel_path: str) -> list[tuple[int | None, str, str]]:
    raw = path.read_text(encoding="utf-8", errors="replace").strip()
    if not raw:
        return []
    parts = _split_long_text(raw)
    if len(parts) == 1:
        return [(None, rel_path, parts[0])]
    return [(None, f"{rel_path} (cz. {idx})", part) for idx, part in enumerate(parts, start=1)]


def extract_file_chunks(path: Path, root_dir: Path) -> list[tuple[int | None, str, str]]:
    """Extract (page_or_slide_num, source_label, text) chunks from a supported document."""
    rel_path = str(path.relative_to(root_dir))
    ext = path.suffix.lower()
    if ext == ".pdf":
        return _extract_pdf_chunks(path, rel_path)
    if ext == ".pptx":
        return _extract_pptx_chunks(path, rel_path)
    if ext in {".doc", ".docx"}:
        return _extract_doc_chunks(path, rel_path)
    if ext in {".md", ".txt"}:
        return _extract_text_chunks(path, rel_path)
    return []


def _dir_digest(root_dir: Path) -> str:
    return hashlib.sha1(str(root_dir.resolve()).encode("utf-8")).hexdigest()[:12]


def db_path_for_dir(root_dir: Path) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR / f"materials_{_dir_digest(root_dir)}.sqlite"


def extracted_dir_for_dir(root_dir: Path) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR / f"extracted_{_dir_digest(root_dir)}"


def _markdown_mirror_path(extracted_root: Path, rel_path: str) -> Path:
    return extracted_root / Path(f"{rel_path}.md")


def _write_markdown_mirror(
    extracted_root: Path,
    rel_path: str,
    chunks: list[tuple[int | None, str, str]],
) -> None:
    out_path = _markdown_mirror_path(extracted_root, rel_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sections = [f"## {label}\n\n{content}" for _, label, content in chunks]
    body = f"# {rel_path}\n\n" + "\n\n---\n\n".join(sections) if sections else f"# {rel_path}\n"
    out_path.write_text(body, encoding="utf-8")


def _has_current_schema(conn: sqlite3.Connection) -> bool:
    cols = {row[1] for row in conn.execute("PRAGMA table_info(chunks)")}
    return "page_num" in cols


def _init_db(conn: sqlite3.Connection) -> None:
    existing_tables = {
        row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if "chunks" in existing_tables and not _has_current_schema(conn):
        conn.execute("DROP TABLE IF EXISTS chunks_fts")
        conn.execute("DROP TABLE IF EXISTS chunks")
        conn.execute("DROP TABLE IF EXISTS files")

    conn.execute(
        "CREATE TABLE IF NOT EXISTS files ("
        "path TEXT PRIMARY KEY, mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS chunks ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "path TEXT NOT NULL, "
        "page_num INTEGER, "
        "source_label TEXT NOT NULL, "
        "content TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5("
        "source_label, content, tokenize='unicode61 remove_diacritics 2')"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chunks_path ON chunks(path)")


def _scan_supported_files(root: Path) -> dict[str, tuple[int, int]]:
    current_files: dict[str, tuple[int, int]] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part.startswith(".") for part in path.relative_to(root).parts):
            continue
        if path.suffix.lower() not in SUPPORTED_EXTS:
            continue
        st = path.stat()
        current_files[str(path)] = (st.st_mtime_ns, st.st_size)
    return current_files


def get_index_status(root_dir: Path) -> IndexStats | None:
    """Return existing index stats if already built with current schema and up to date."""
    root = root_dir.expanduser().resolve()
    if not root.is_dir():
        return None
    db_path = db_path_for_dir(root)
    if not db_path.exists():
        return None

    current_files = _scan_supported_files(root)
    with sqlite3.connect(db_path) as conn:
        if not _has_current_schema(conn):
            return None
        _init_db(conn)
        existing = {
            row[0]: (row[1], row[2])
            for row in conn.execute("SELECT path, mtime_ns, size FROM files")
        }
        if existing != current_files:
            return None
        total_chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]

    return IndexStats(
        total_files=len(current_files),
        updated_files=0,
        total_chunks=total_chunks,
    )


def sync_index(
    root_dir: Path,
    force_rebuild: bool = False,
    on_progress: Callable[[int, int, Path], None] | None = None,
) -> tuple[Path, IndexStats]:
    """Incrementally convert supported files into clean Markdown mirrors and SQLite FTS5."""
    root = root_dir.expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"Folder materiałów nie istnieje: {root}")

    db_path = db_path_for_dir(root)
    extracted_root = extracted_dir_for_dir(root)
    if force_rebuild:
        db_path.unlink(missing_ok=True)
        shutil.rmtree(extracted_root, ignore_errors=True)

    current_files = _scan_supported_files(root)
    updated_files = 0

    with sqlite3.connect(db_path) as conn:
        _init_db(conn)
        existing = {
            row[0]: (row[1], row[2])
            for row in conn.execute("SELECT path, mtime_ns, size FROM files")
        }

        removed = set(existing.keys()) - set(current_files.keys())
        for path_str in removed:
            _delete_file_rows(conn, path_str)
            try:
                rel = str(Path(path_str).relative_to(root))
                _markdown_mirror_path(extracted_root, rel).unlink(missing_ok=True)
            except ValueError:
                pass
            updated_files += 1

        to_process = [
            (path_str, meta)
            for path_str, meta in current_files.items()
            if existing.get(path_str) != meta
        ]
        total_todo = len(to_process)

        for idx, (path_str, meta) in enumerate(to_process, start=1):
            src_path = Path(path_str)
            if on_progress is not None:
                on_progress(idx, total_todo, src_path)

            _delete_file_rows(conn, path_str)
            chunks = extract_file_chunks(src_path, root)
            rel_path = str(src_path.relative_to(root))
            _write_markdown_mirror(extracted_root, rel_path, chunks)

            for page_num, source_label, content in chunks:
                cur = conn.execute(
                    "INSERT INTO chunks (path, page_num, source_label, content) VALUES (?, ?, ?, ?)",
                    (path_str, page_num, source_label, content),
                )
                conn.execute(
                    "INSERT INTO chunks_fts (rowid, source_label, content) VALUES (?, ?, ?)",
                    (cur.lastrowid, source_label, content),
                )
            conn.execute(
                "INSERT OR REPLACE INTO files (path, mtime_ns, size) VALUES (?, ?, ?)",
                (path_str, meta[0], meta[1]),
            )
            updated_files += 1

        total_chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        conn.commit()

    return db_path, IndexStats(
        total_files=len(current_files),
        updated_files=updated_files,
        total_chunks=total_chunks,
    )


def _delete_file_rows(conn: sqlite3.Connection, path_str: str) -> None:
    rowids = [r[0] for r in conn.execute("SELECT id FROM chunks WHERE path = ?", (path_str,))]
    for rid in rowids:
        conn.execute("DELETE FROM chunks_fts WHERE rowid = ?", (rid,))
    conn.execute("DELETE FROM chunks WHERE path = ?", (path_str,))
    conn.execute("DELETE FROM files WHERE path = ?", (path_str,))


def build_fts_query(query_text: str) -> str:
    """Turn OCR text into a forgiving FTS5 OR query with Polish stem prefixes."""
    raw_tokens = re.findall(r"[0-9A-Za-zÀ-ÖØ-öø-ÿĄĆĘŁŃÓŚŹŻąćęłńóśźż_]+", query_text)
    terms: list[str] = []
    seen: set[str] = set()

    for tok in raw_tokens:
        low = tok.lower()
        if len(low) < 3 and not tok.isupper():
            continue
        if low in STOPWORDS:
            continue
        candidates = [f"{low}*"]
        if len(low) >= 6:
            candidates.append(f"{low[:-2]}*")
        for cand in candidates:
            if cand not in seen:
                seen.add(cand)
                terms.append(cand)
        if len(terms) >= 24:
            break

    return " OR ".join(terms)


def search_materials(
    root_dir: Path,
    query_text: str,
    limit: int = 6,
    max_total_chars: int = 6000,
) -> list[MaterialHit]:
    """Ensure index is fresh and return top matching material excerpts."""
    db_path, _ = sync_index(root_dir)
    fts_query = build_fts_query(query_text)
    if not fts_query:
        return []

    hits: list[MaterialHit] = []
    total_chars = 0

    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT c.path, c.page_num, c.source_label, c.content, bm25(chunks_fts) AS rank
            FROM chunks_fts
            JOIN chunks c ON c.id = chunks_fts.rowid
            WHERE chunks_fts MATCH ?
            ORDER BY rank
            LIMIT ?
            """,
            (fts_query, limit),
        ).fetchall()

    for path_str, page_num, source_label, content, rank in rows:
        if total_chars + len(content) > max_total_chars and hits:
            break
        hits.append(
            MaterialHit(
                file_path=Path(path_str),
                page_num=page_num,
                source_label=source_label,
                content=content,
                score=float(rank),
            )
        )
        total_chars += len(content)

    return hits


def render_pdf_hit_images(
    hits: list[MaterialHit],
    out_dir: Path,
    max_images: int = 2,
) -> list[tuple[str, Path]]:
    """Render top matching PDF pages with visual layouts/diagrams to JPG images."""
    import pymupdf

    rendered: list[tuple[str, Path]] = []
    seen_pages: set[tuple[Path, int]] = set()

    for hit in hits:
        if len(rendered) >= max_images:
            break
        if hit.page_num is None or hit.file_path.suffix.lower() != ".pdf":
            continue
        key = (hit.file_path, hit.page_num)
        if key in seen_pages or not hit.file_path.exists():
            continue
        seen_pages.add(key)

        try:
            with pymupdf.open(hit.file_path) as doc:
                page = doc[hit.page_num - 1]
                has_visuals = len(page.get_images()) > 0 or len(page.get_drawings()) > 5
                if not has_visuals:
                    continue
                out_path = out_dir / f"quiz_ref_{len(rendered) + 1}.jpg"
                pix = page.get_pixmap(dpi=140)
                pix.save(str(out_path))
                rendered.append((hit.source_label, out_path))
        except Exception:
            continue

    return rendered
