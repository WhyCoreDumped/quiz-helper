# Search Architecture Decisions & Empirical Benchmarks

This document records the architectural decisions for `quiz-helper`'s retrieval and ranking subsystem, backed by empirical benchmarks on two real Polish/English academic datasets:
- **`wi`**: `/home/wpersak/Downloads/DATASET/wi` (5 PDFs, **386 chunks**, extracted in 11.01 s)
- **`rpi`**: `/home/wpersak/Downloads/DATASET/rpi` (8 PDFs, **606 chunks**, extracted in 45.15 s)

All benchmarks were executed on CPU (AMD Ryzen 5 7600, 30 GB RAM, Python 3.12) across **40 standard quiz queries** (20 `wi` + 20 `rpi` covering exact/acronyms, Polish inflection, noisy OCR with `A/B/C/D` distractors, semantic paraphrases, and tables/diagrams) plus **8 cross-lingual (EN→PL) / zero-overlap paraphrase queries**.

---

## ADR-006: Upgraded SQLite `FTS5 v2` as the Always-On Lexical Backbone

- **Decision**: Keep SQLite FTS5 as the core zero-dependency retrieval engine (`SCHEMA_VERSION = 3`) with four targeted fixes:
  1. Normalize Polish `ł`/`Ł` → `l`/`L` and strip combining diacritics (`fold_polish`) before indexing and querying (`unicode61 remove_diacritics 2` does not fold stroked `ł`/`Ł`).
  2. Drop 1–2 character tokens in `build_fts_queries` (eliminating `a*`–`d*` wildcards generated from multiple-choice option labels `A`, `B`, `C`, `D`).
  3. Weight `content` 5× higher than `source_label` (`bm25(chunks_fts, 0.2, 1.0)`), add `prefix='2 3'`, and use a tiered `AND` → `OR` query cascade.
  4. Enable `PRAGMA journal_mode=WAL; synchronous=NORMAL;`.
- **Empirical Evidence (`wi` + `rpi`, 40 queries)**:

| Method | `wi` H@1 / H@6 / MRR@6 | `rpi` H@1 / H@6 / MRR@6 | 40-Query Avg MRR@6 | Warm Query (med) | Python Cold-Start |
|---|---|---|---|---|---|
| `FTS5 Current` (baseline) | 85% / 100% / 0.896 | 80% / 90% / 0.835 | 0.866 | 0.55–1.33 ms | — |
| **`FTS5 v2`** | **85% / 100% / 0.917** | 80% / **95%** / 0.847 | **0.882** | **0.42–0.69 ms** | **1.2 ms** |
| `bm25s` (BM25+ + PL-stem) | 85% / 95% / 0.892 | **85% / 95% / 0.875** | **0.883** | **0.08–0.09 ms** | 67.1 ms |

  - `FTS5 v2` matched `bm25s` (BM25+) in overall MRR@6 (`0.882` vs `0.883`), achieved **100% H@3 on `wi`**, cut warm query latency in half (`0.42–0.69 ms`), kept cold-start at **1.2 ms** (vs `67.1 ms` for `bm25s`), and required **0 extra dependencies** or separate index files.

---

## ADR-007: Decouple `sync_index()` from the Hot Query Path

- **Decision**: Default `search_materials(..., auto_sync=False)` so live quiz queries never run `rglob("*")` + `stat()` or block on synchronous PDF extraction/OCR. Move `get_index_status()` in `menubar.py` off the main UI thread into a background worker running every 30s instead of every 2s.
- **Rationale**:
  - Course materials remain constant during a quiz session; indexing is an explicit preprocessing step (`quiz-prepare`).
  - Removing `sync_index()` from `ask.py` eliminates multi-second filesystem/OCR stalls during time-sensitive quiz lookups.

---

## ADR-008: Hardware-Adaptive Search Profiles (`fast` / `balanced` / `best`) & Rejected ML Alternatives

- **Decision**: Provide three selectable profiles via `QUIZ_SEARCH_MODE` (or `quiz-prepare --mode`):
  - **`fast`** *(default)*: `FTS5 v2` only (`1.2 ms` cold start, `0.4–0.7 ms` warm query, 0 MB ML deps).
  - **`balanced`**: `FTS5 v2` first (`<1 ms` on 90%+ of queries); lazily loads `fastembed` (`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, `.vecs.npz`) **only** when `FTS5 v2` returns `< 3` hits.
  - **`best`**: Always combines `FTS5 v2` + `paraphrase-multilingual-MiniLM-L12-v2` via weighted RRF (`0.65` lexical + `0.35` semantic).
  - Switching from `fast` to `balanced`/`best` embeds `chunks.content` directly from SQLite (`+2.82 s` for `wi`, `+4.81 s` for `rpi`, `1.5 KB/chunk` `.vecs.npz`) without re-extracting PDFs, and gracefully degrades to `fast` if the optional `[semantic]` extra is not installed.

- **Empirical Evidence on Semantic, Reranker, and Cross-Lingual Benchmarks**:

| Method | 40-Query MRR@6 | 8 EN→PL H@1 / H@6 | Warm Query (med) | Python Cold-Start | Disk Overhead (`rpi` 606 chunks) |
|---|---|---|---|---|---|
| `FTS5 v2` | **0.882** | 25.0% / 62.5% | **0.42–0.69 ms** | **1.2 ms** | 836 KB (`.sqlite`) |
| `mMiniLM` dense only (`fastembed`) | 0.722 | **75.0% / 87.5%** | 2.45–3.73 ms | 837.5 ms | +909 KB (`.npy`) + ~220 MB model |
| `Model2Vec` (`potion-multilingual-128M`) | 0.664 | — | 0.04–0.05 ms | **4,257.0 ms** | +606 KB (`.npy`) + ~500 MB model |
| Hybrid + `FlashRank` (`MultiBERT-L-12`) | 0.501 | — | **623–686 ms** | 4,304 ms | +150 MB ONNX |

- **Why Alternatives Were Rejected**:
  - **`FlashRank` (`ms-marco-MultiBERT-L-12`)**: Added `623–686 ms` per query and *dropped* H@1 from 80–85% to 25–45% (MS MARCO web-passage training mis-ranks short Polish slide fragments and tables).
  - **`Model2Vec` (`potion-multilingual-128M`)**: Despite `0.04 ms` dot-product speed, Python/HF import cold-start took **4.26 seconds** (`5×` slower than `fastembed` ONNX `837.5 ms`) and had weaker standalone accuracy (`0.664` MRR@6).
  - **Naive 50/50 RRF & Zero-Score `bm25s` RRF**: Blindly blending dense vectors into every query diluted lexical H@1 (`82.5–85%` → `65–77.5%`), and `bm25s` zero-score padding drowned out `mMiniLM` on EN→PL queries (`87.5%` → `12.5%` H@6). Conditional fallback (`balanced`) and score-filtered RRF (`best`) avoid both pitfalls.
  - **SPLADE (`Splade_PP_en_v1`) & ColBERT (`jina-colbert-v2`)**: `Splade_PP_en_v1` is English-only (breaks on Polish), and `jina-colbert-v2` (560M) requires 15–40 min CPU indexing and ~2.2 GB RAM.
