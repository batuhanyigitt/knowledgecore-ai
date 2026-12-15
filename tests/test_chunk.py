"""Chunks are contiguous excerpts of one page, sized within limits, with stable ids."""

import pytest
from conftest import REPO

from knowledgecore.corpus import DocFormat, Document, load_corpus
from knowledgecore.ingest import ChunkSettings, Page, chunk_pages, extract_pages
from knowledgecore.ingest.chunk import sections, split_text
from knowledgecore.ingest.parse import squash

CORPUS = load_corpus(REPO / "corpus")
SETTINGS = ChunkSettings()

POLICY = """Updated 1 May 2026

## Returns

You have 30 days.

### Furniture

Pickup costs 149 PLN.

## Refunds

Within 14 days.
"""


def test_markdown_sections_carry_their_heading_path() -> None:
    assert sections(POLICY) == [
        ("", "Updated 1 May 2026"),
        ("Returns", "## Returns\n\nYou have 30 days."),
        ("Returns > Furniture", "### Furniture\n\nPickup costs 149 PLN."),
        ("Refunds", "## Refunds\n\nWithin 14 days."),
    ]


def test_small_sections_are_merged_and_ids_follow_page_and_position() -> None:
    chunks = chunk_pages("acme-policy", DocFormat.MARKDOWN, [Page(1, POLICY.strip())], SETTINGS)
    assert [chunk.id for chunk in chunks] == ["acme-policy#p1-c1"]
    assert chunks[0].heading == "Returns / Returns > Furniture / Refunds"


def test_large_sections_stay_apart() -> None:
    body = "\n\n".join(f"## Part {n}\n\n" + "word " * 60 for n in range(1, 4))
    chunks = chunk_pages("acme-guide", DocFormat.MARKDOWN, [Page(1, body)], SETTINGS)
    assert [chunk.heading for chunk in chunks] == ["Part 1", "Part 2", "Part 3"]
    assert [chunk.ordinal for chunk in chunks] == [1, 2, 3]


def test_an_oversized_text_is_cut_at_paragraphs_into_pieces_of_similar_size() -> None:
    paragraphs = [f"Paragraph {n}. " + "text " * 50 for n in range(10)]  # about 2,700 characters
    pieces = split_text("\n\n".join(paragraphs), max_chars=1200)
    assert len(pieces) == 3
    assert all(len(piece) <= 1200 for piece in pieces)
    assert max(map(len, pieces)) - min(map(len, pieces)) < 300
    assert "\n\n".join(pieces) == "\n\n".join(paragraphs)


def test_a_single_huge_line_is_cut_at_spaces_and_a_huge_word_by_length() -> None:
    assert all(len(piece) <= 100 for piece in split_text("word " * 100, max_chars=100))
    assert split_text("x" * 250, max_chars=100) == ["x" * 100, "x" * 100, "x" * 50]


def test_pages_are_never_mixed() -> None:
    pages = [Page(1, "First page. " * 30), Page(2, "Second page. " * 30)]
    chunks = chunk_pages("acme-manual", DocFormat.PDF, pages, SETTINGS)
    assert [chunk.id for chunk in chunks] == ["acme-manual#p1-c1", "acme-manual#p2-c1"]
    assert "Second" not in chunks[0].text


def test_settings_must_make_sense() -> None:
    with pytest.raises(ValueError):
        ChunkSettings(max_chars=100, min_chars=100)


@pytest.mark.parametrize("document", CORPUS.documents, ids=lambda d: d.id)
def test_committed_documents_chunk_into_complete_bounded_excerpts(document: Document) -> None:
    pages = extract_pages(CORPUS, document)
    chunks = chunk_pages(document.id, document.format, pages, SETTINGS)
    assert chunks
    assert chunk_pages(document.id, document.format, pages, SETTINGS) == chunks, "chunking is deterministic"
    for page in pages:
        on_page = [chunk for chunk in chunks if chunk.page == page.number]
        assert [chunk.ordinal for chunk in on_page] == list(range(1, len(on_page) + 1))
        # Nothing lost, nothing repeated: in order, the chunks are the page.
        assert squash(" ".join(chunk.text for chunk in on_page)) == squash(page.text)
        for chunk in on_page:
            assert chunk.id == f"{document.id}#p{page.number}-c{chunk.ordinal}"
            assert len(chunk.text) <= SETTINGS.max_chars


def test_chunk_ids_are_unique_across_the_corpus() -> None:
    ids = [
        chunk.id
        for document in CORPUS.documents
        for chunk in chunk_pages(document.id, document.format, extract_pages(CORPUS, document), SETTINGS)
    ]
    assert len(ids) == len(set(ids))
