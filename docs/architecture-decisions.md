# Architecture Decisions & Empirical Benchmarks

This document records the key architectural decisions for the `quiz-helper` document processing and indexing pipeline, backed by empirical benchmarks on the real-life Polish/English academic dataset at `/home/wpersak/Downloads/rpi/` (8 PDFs, 348 pages total, 19 tables).

---

## ADR-001: Unified Markdown Extraction (`pymupdf4llm` + `markitdown` + Smart OCR)

- **Decision**: Convert all supported formats (`.pdf`, `.pptx`, `.docx`, `.doc`, `.xlsx`, `.html`, `.md`, `.txt`) into structured page/slide-indexed Markdown first, using `pymupdf4llm.to_markdown(page_chunks=True)` for PDFs, `python-pptx` for slide-indexed PPTX Markdown, `markitdown` for Office/HTML, and `textutil`/`soffice` fallback for legacy `.doc`.
- **Empirical Evidence (`/home/wpersak/Downloads/rpi/`)**:
  - Compared `pymupdf4llm` vs. raw `pymupdf.get_text("text")` on `RPI_2026_1`, `RPI_2026_7`, and `RPI_SkalMetZwin_26_27`.
  - Raw `pymupdf` duplicated PowerPoint shadow/overlay text layers (inflating Polish word counts on titles), whereas `pymupdf4llm` deduplicated them cleanly, preserved `100%` of Polish diacritics (`0` `\ufffd` chars), converted Wingdings bullets (`\uf0d8`) to `- `, emitted 38–64 `#`/`##`/`###` headings per deck, and extracted `19/19` tables as valid Markdown pipe tables.
  - Inspecting the 8 low-text pages (`< 50` chars) showed `0` full-page scans, 4 diagram slides with large embedded figures (`35%–68%` of page area), and 4 sparse divider slides with small decorative icons (`2%–8%` area). Triggering OCR only when `len(text) < 20` with images **or** `len(text) < 50` with an image covering `>= 35%` of page area captures diagram text without wasting OCR on divider icons.

---

## ADR-002: Frequency-Based Boilerplate Removal vs. Fixed Margin Clipping

- **Decision**: Strip standalone page-number lines via regex and strip top/bottom lines that repeat across `>= 40%` of pages in a document. **Do not** use fixed PDF margin clipping (`< 40–50pt`).
- **Empirical Evidence (all 8 `rpi` PDFs)**:
  - **Fixed margin clipping (`< 40pt` / `50pt`)**: Almost every slide title on standard `780×540pt` lecture decks sits at `y0 = 14.8–31.6pt`. Top clipping destroyed **31–87 slide titles per deck**, and bottom clipping destroyed **1–52 real content/citation lines per deck**.
  - **Frequency-based (`>= 40%`) + page-number regex**: Cleanly removed `© PG` / `©  PG` (32–54 hits/deck) and `- N -` slide numbers with **0 false positives** across all 8 PDFs.
  - **BM25 impact**: Reduced boilerplate pollution in top-3 search hits from **17/18 (94%)** in the baseline to **0/18 (0%)**.

---

## ADR-003: Structural + TF-IDF Lexical Chunking vs. Local Embeddings (`fastembed`)

- **Decision**: Use Markdown heading hierarchy + paragraph boundaries + lightweight pure-Python TF-IDF cosine similarity (`< 0.08` topic-shift split) instead of local transformer embeddings.
- **Empirical Evidence (`RPI_2026_3` & `Programista w erze AI`)**:
  - `fastembed` (`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`) added **+298 MB** disk footprint (`57.4 MB` deps + `241 MB` ONNX model), **~2.2s** warm load, and **0.79–1.17s** per PDF. Because pure sentence-to-sentence cosine distance ignored Markdown `#` headings, it frequently merged trailing slide footers with the next slide's heading.
  - Structural + TF-IDF lexical chunking ran in **< 3 ms** per PDF (**~300–400x faster**), added **0 MB** of dependencies, and produced cleaner topic boundaries anchored on slide/section headings.

---

## ADR-004: Isolated Table Chunking with Folded Headings & Repeated Headers

- **Decision**: Emit every detected Markdown table as its own dedicated chunk, fold any immediately preceding heading into the table chunk, normalize `<br>` tags inside cells to spaces, and split oversized tables (`> 1600` chars) strictly at row boundaries with the Markdown header + separator repeated.
- **Empirical Evidence**:
  - `16/19` tables in `rpi` contained `<br>` tags inside multi-line cells; normalizing them cleans FTS5 tokenization.
  - In the baseline pipeline, large tables (e.g., `RPI_2026_7` p.30–31, 1793 chars) were sliced mid-row without column headers. Row-splitting with repeated headers eliminated mid-row cuts (`0/18` in top-3 hits).
  - Our BM25 test initially caught that leaving a standalone `44–118` char heading chunk before an isolated table caused BM25 to rank the tiny heading-only chunk into the top-3 ahead of the table itself; folding the heading into the table chunk resolved this.

---

## ADR-005: Standard-Library `sqlite3` + `PRAGMA user_version` vs. SQLAlchemy/Alembic

- **Decision**: Keep Python's standard-library `sqlite3` with `PRAGMA user_version = 2` for automatic cache invalidation rather than adding SQLAlchemy or Alembic.
- **Rationale**: `.cache/materials_<digest>.sqlite` is a derived, reconstructible search index of 3 tables (`files`, `chunks`, `chunks_fts`). SQLAlchemy's ORM does not natively abstract SQLite `FTS5` virtual tables or `bm25()` queries, and Alembic is meant for persistent databases where schema migrations must preserve user data—whereas a search index should simply drop and re-sync from source files when the extraction/chunking version changes.
