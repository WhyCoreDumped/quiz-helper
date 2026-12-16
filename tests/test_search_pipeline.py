"""Unit tests for FTS5 v2 search, Polish folding, BM25F weights, and search profiles."""

from __future__ import annotations

from pathlib import Path

from quiz_helper.config import get_search_mode
from quiz_helper.pipeline import index as idx_mod


def test_fold_polish_strips_diacritics_and_stroked_l():
    assert idx_mod.fold_polish("Żółć gęślą jaźń ŁÓDŹ") == "Zolc gesla jazn LODZ"


def test_build_fts_queries_drops_option_letters_and_handles_punctuation():
    and_q, or_q = idx_mod.build_fts_queries(
        "Pytanie 1 - Co to jest A B C D refaktoryzacja AND -test *broken?"
    )
    or_terms = or_q.split(" OR ")
    for letter in ("a", "b", "c", "d"):
        assert f'"{letter}"' not in or_terms
        assert f"{letter}*" not in or_terms
    assert '"refaktoryzacja"' in or_terms
    assert "refaktoryzac*" in or_terms
    assert '"broken"' in or_terms
    assert "AND" in and_q


def test_build_fts_queries_preserves_short_acronyms_and_2d_3d():
    _, or_q = idx_mod.build_fts_queries("Porównanie modeli 2D i 3D oraz AI na IP")
    or_terms = or_q.split(" OR ")
    assert '"2d"' in or_terms
    assert '"3d"' in or_terms
    assert '"ai"' in or_terms
    assert '"ip"' in or_terms
    assert '"na"' not in or_terms


def test_get_search_mode_validation(tmp_path: Path, monkeypatch):
    from quiz_helper import config as cfg

    mode_file = tmp_path / "quiz_search_mode.txt"
    monkeypatch.setattr(cfg, "SEARCH_MODE_PATH", mode_file)
    monkeypatch.delenv("QUIZ_SEARCH_MODE", raising=False)
    assert get_search_mode() == "fast"

    monkeypatch.setenv("QUIZ_SEARCH_MODE", "best")
    assert get_search_mode() == "best"

    mode_file.write_text("balanced\n", encoding="utf-8")
    assert get_search_mode() == "balanced"

    mode_file.write_text("invalid-value", encoding="utf-8")
    assert get_search_mode() == "best"

    assert get_search_mode("BALANCED") == "balanced"
    assert get_search_mode("best") == "best"
    assert get_search_mode("unknown") == "fast"


def test_search_materials_polish_l_folding_and_bm25_weights(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(idx_mod, "CACHE_DIR", tmp_path / ".cache")
    docs = tmp_path / "docs"
    docs.mkdir()

    # File whose name contains the keyword, but body is unrelated
    (docs / "refaktoryzacja_notes.md").write_text(
        "# Notatki\n\nDzisiaj omawiamy bazy danych i indeksy B-tree.",
        encoding="utf-8",
    )
    # File whose body actually explains refaktoryzacja + Polish ł
    (docs / "wyklad.md").write_text(
        "# Wzorce czystego kodu\n\nGłównym celem refaktoryzacji jest poprawa czytelności kodu bez zmiany działania.",
        encoding="utf-8",
    )

    idx_mod.sync_index(docs)
    hits = idx_mod.search_materials(
        docs,
        "glownym celem refaktoryzacja czytelnosci",
        auto_sync=False,
        mode="fast",
    )
    assert hits
    assert hits[0].file_path.name == "wyklad.md"


def test_search_materials_auto_sync_false_is_read_only(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(idx_mod, "CACHE_DIR", tmp_path / ".cache")
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("# Scrum\n\nCodzienny Scrum trwa 15 minut.", encoding="utf-8")

    idx_mod.sync_index(docs)

    # Add a new file after initial sync
    (docs / "b.md").write_text("# Kanban\n\nLimit WIP ogranicza pracę w toku.", encoding="utf-8")

    # Read-only query should not scan/index b.md
    hits_ro = idx_mod.search_materials(docs, "Kanban limit WIP", auto_sync=False, mode="fast")
    assert all(h.file_path.name != "b.md" for h in hits_ro)

    # Explicit auto_sync=True picks up b.md
    hits_sync = idx_mod.search_materials(docs, "Kanban limit WIP", auto_sync=True, mode="fast")
    assert any(h.file_path.name == "b.md" for h in hits_sync)


def test_balanced_mode_gracefully_falls_back_when_fastembed_missing(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(idx_mod, "CACHE_DIR", tmp_path / ".cache")
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("# Sonifikacja\n\nZamiana danych na sygnał akustyczny.", encoding="utf-8")
    idx_mod.sync_index(docs)

    def _raise_import(*_args, **_kwargs):
        raise ImportError("no fastembed")

    monkeypatch.setattr(idx_mod, "_get_embedder", _raise_import)
    hits = idx_mod.search_materials(docs, "Sonifikacja", auto_sync=False, mode="balanced")
    assert len(hits) == 1
    assert hits[0].file_path.name == "a.md"
