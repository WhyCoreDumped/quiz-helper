"""Unit and integration tests for the unified Markdown extraction, preprocessing, and chunking pipeline."""

from __future__ import annotations

from pathlib import Path

from pptx import Presentation

import quiz_helper.pipeline.index as materials_index
from quiz_helper.pipeline.markdown import (
    PageMarkdown,
    chunk_markdown_pages,
    clean_noise_characters,
    normalize_markdown_tables,
    preprocess_pages,
    remove_repeating_boilerplate,
)


def test_clean_noise_characters_and_dehyphenation():
    raw = "Słowo-\npodział i\u200b ukryty\ufeff znak\ufffd.\n\uf0d8 Pierwszy punkt\n\n\n\nDrugi akapit"
    cleaned = clean_noise_characters(raw)
    assert "Słowopodział" in cleaned
    assert "\u200b" not in cleaned
    assert "\ufeff" not in cleaned
    assert "\ufffd" not in cleaned
    assert "- Pierwszy punkt" in cleaned
    assert "\n\n\n" not in cleaned


def test_normalize_markdown_tables_strips_br_and_empty_rows():
    raw = (
        "| **Kolumna A** | **Kolumna B** |\n"
        "| --- | --- |\n"
        "| Pierwsza<br>linia |   Wartość   1  |\n"
        "|   |   |\n"
        "| Druga<br/>linia | Wartość 2 |\n"
    )
    norm = normalize_markdown_tables(raw)
    lines = norm.splitlines()
    assert len(lines) == 4
    assert lines[2] == "| Pierwsza linia | Wartość 1 |"
    assert lines[3] == "| Druga linia | Wartość 2 |"


def test_remove_repeating_boilerplate_preserves_titles():
    pages = [
        PageMarkdown(i, f"deck.pdf (str. {i})", f"## Slajd {i}\n\nTreść slajdu nr {i}.\n\n© PG\n- {i} -")
        for i in range(1, 6)
    ]
    cleaned = remove_repeating_boilerplate(pages)
    assert len(cleaned) == 5
    for i, p in enumerate(cleaned, start=1):
        assert f"## Slajd {i}" in p.markdown
        assert f"Treść slajdu nr {i}." in p.markdown
        assert "© PG" not in p.markdown
        assert f"- {i} -" not in p.markdown


def test_table_isolated_with_folded_heading_and_row_split_repeats_header():
    rows = "\n".join(f"| Rola {i} | Opis roli numer {i} w zespole |" for i in range(1, 25))
    md = (
        "## Adaptacje Scruma\n\n"
        f"| Rola | Opis |\n| --- | --- |\n{rows}\n\n"
        "## Podsumowanie\n\n"
        "Krótki opis pod tabelą."
    )
    chunks = chunk_markdown_pages([PageMarkdown(1, "doc.pdf (str. 1)", md)], max_chars=450)
    table_chunks = [c for c in chunks if c.is_table]
    prose_chunks = [c for c in chunks if not c.is_table]

    assert len(table_chunks) >= 2
    for tc in table_chunks:
        assert tc.content.startswith("## Adaptacje Scruma\n\n| Rola | Opis |\n| --- | ---")
        assert len(tc.content) <= int(450 * 1.1)

    # No tiny standalone "## Adaptacje Scruma" prose chunk should be emitted
    assert all(pc.content != "## Adaptacje Scruma" for pc in prose_chunks)
    assert any("Krótki opis pod tabelą." in pc.content for pc in prose_chunks)


def test_syntax_aware_sentence_splitting_and_overlap():
    s1 = "Pierwsze zdanie np. z polskim skrótem trwa długo i opisuje ważne pojęcie."
    s2 = "Drugie zdanie m.in. wyjaśnia kolejny element bez przerywania w połowie."
    s3 = "Trzecie zdanie kończy cały wywód i zawiera kluczowe słowo końcowe."
    md = f"## Wstęp\n\n{s1} {s2} {s3}"

    chunks = chunk_markdown_pages([PageMarkdown(1, "notes.md", md)], max_chars=140, overlap_chars=90)
    assert len(chunks) >= 2
    # Sentences must not be cut mid-word or on "np." / "m.in."
    assert "np. z polskim" in chunks[0].content
    # Overlap carries trailing sentence into next chunk
    assert s2 in chunks[1].content or s1 in chunks[1].content


def test_semantic_tfidf_split_on_topic_shift():
    p1 = (
        "Scrum opiera się na empiryzmie, przejrzystości, inspekcji i adaptacji. "
        "Zespół scrumowy składa się z Właściciela Produktu, Scrum Mastera oraz Deweloperów. "
        "Sprint trwa maksymalnie miesiąc i kończy się przeglądem przyrostu oraz retrospektywą. "
        "Backlog produktu stanowi uporządkowaną listę wymagań i celów produktowych."
    )
    p2 = (
        "Infrastruktura sieciowa wykorzystuje protokoły BGP, OSPF oraz mechanizmy VLAN. "
        "Przełączniki warstwy trzeciej realizują routing pakietów pomiędzy podsieciami IPv6."
    )
    md = f"## Różne tematy\n\n{p1}\n\n{p2}"
    chunks = chunk_markdown_pages([PageMarkdown(1, "mixed.md", md)], max_chars=1600)
    assert len(chunks) == 2
    assert "Scrum" in chunks[0].content
    assert "BGP" in chunks[1].content


def test_end_to_end_sync_and_search_with_pptx_and_md(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(materials_index, "CACHE_DIR", tmp_path / ".cache")
    docs_dir = tmp_path / "materials"
    docs_dir.mkdir()

    # Create a PPTX with a table and notes
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "Porównanie metodyk"
    tbl = slide.shapes.add_table(3, 2, 100, 100, 500, 300).table
    tbl.cell(0, 0).text = "Metodyka"
    tbl.cell(0, 1).text = "Cecha"
    tbl.cell(1, 0).text = "Scrum"
    tbl.cell(1, 1).text = "Iteracje zwane Sprintami"
    tbl.cell(2, 0).text = "Kanban"
    tbl.cell(2, 1).text = "Ciągły przepływ i limit WIP"
    prs.save(str(docs_dir / "wyklad.pptx"))

    (docs_dir / "notatki.md").write_text(
        "# Agile\n\nManifest Zwinny stawia ludzi i interakcje ponad procesy i narzędzia.",
        encoding="utf-8",
    )

    db_path, stats = materials_index.sync_index(docs_dir)
    assert db_path.exists()
    assert stats.total_files == 2
    assert stats.total_chunks >= 2

    hits = materials_index.search_materials(docs_dir, "Która metodyka stosuje ciągły przepływ i limit WIP?")
    assert hits
    assert any("Kanban" in h.content and "| Metodyka | Cecha |" in h.content for h in hits)
