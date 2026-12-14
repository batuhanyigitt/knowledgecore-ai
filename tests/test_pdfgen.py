from datetime import date
from pathlib import Path

import pytest
from conftest import CorpusFactory, doc_entry
from pypdf import PdfReader

from knowledgecore.corpus import AccessLevel, DocFormat, Document, canary_for, load_corpus
from knowledgecore.validate import validate_corpus

pdfgen = pytest.importorskip("knowledgecore.pdfgen", exc_type=ImportError)

SOURCE = """# Güvenlik ve bakım

## Kurulum

Şişe ısıtıcıyı düz bir yüzeye koyun. **Önemli:** suya daldırmayın.

- Pielęgnacja dębu & Größe < 3
- Second bullet

| Parameter | Value |
|---|---|
| Power | 300 W |

> **Warning:** Keep away from children.

<<<pagebreak>>>

## Second page

1. First step
2. Second step
"""


def make_doc(access_level: AccessLevel = AccessLevel.INTERNAL) -> Document:
    return Document(
        id="acme-manual",
        tenant="acme",
        access_level=access_level,
        format=DocFormat.PDF,
        title="Güvenlik ve bakım",
        doc_type="manual",
        language="en",
        version="1",
        effective_date=date(2026, 1, 1),
        canary=None if access_level is AccessLevel.PUBLIC else canary_for("acme-manual"),
    )


def test_the_text_comes_back_out_of_the_pdf_including_turkish_and_polish_letters(tmp_path: Path) -> None:
    out = tmp_path / "manual.pdf"
    pdfgen.build_pdf(SOURCE, out, doc=make_doc(), tenant_name="Acme")
    reader = PdfReader(out)
    first, second = (page.extract_text() for page in reader.pages)
    assert "Şişe ısıtıcıyı düz bir yüzeye koyun." in first
    assert "Pielęgnacja dębu & Größe < 3" in first
    assert "Warning: Keep away from children." in first
    assert "First step" in second
    assert reader.metadata is not None
    assert (reader.metadata.title, reader.metadata.author, reader.metadata.subject) == (
        "Güvenlik ve bakım",
        "Acme",
        "acme-manual",
    )


def test_every_page_carries_the_classification_canary_and_page_count(tmp_path: Path) -> None:
    out = tmp_path / "manual.pdf"
    pdfgen.build_pdf(SOURCE, out, doc=make_doc(), tenant_name="Acme")
    pages = [page.extract_text() for page in PdfReader(out).pages]
    for number, text in enumerate(pages, start=1):
        assert f"Internal · Ref {canary_for('acme-manual')}" in text
        assert f"Page {number} of 2" in text


def test_a_public_pdf_says_public_and_carries_no_canary(tmp_path: Path) -> None:
    out = tmp_path / "manual.pdf"
    pdfgen.build_pdf(SOURCE, out, doc=make_doc(AccessLevel.PUBLIC), tenant_name="Acme")
    text = PdfReader(out).pages[0].extract_text()
    assert "Public" in text
    assert "KC-" not in text


def test_the_build_is_deterministic(tmp_path: Path) -> None:
    first, second = tmp_path / "a.pdf", tmp_path / "b.pdf"
    pdfgen.build_pdf(SOURCE, first, doc=make_doc(), tenant_name="Acme")
    pdfgen.build_pdf(SOURCE, second, doc=make_doc(), tenant_name="Acme")
    assert first.read_bytes() == second.read_bytes()


def test_a_source_must_start_with_a_title() -> None:
    with pytest.raises(ValueError, match="must start with"):
        pdfgen.parse_source("Just a paragraph.\n")


def test_a_built_pdf_passes_validation_and_an_edited_source_shows_up_as_stale(make_corpus: CorpusFactory) -> None:
    entry = doc_entry("acme-manual", "internal", format="pdf", title="Güvenlik ve bakım", doc_type="manual")
    root = make_corpus([entry])
    sources = root.parent / "corpus_src" / "pdf"
    (sources / "acme").mkdir(parents=True)
    (sources / "acme" / "acme-manual.md").write_text(SOURCE, encoding="utf-8")
    corpus = load_corpus(root)
    pdfgen.build_corpus_pdfs(corpus, sources)

    assert validate_corpus(root, sources, check_shape=False) == []
    assert pdfgen.stale_pdfs(corpus, sources) == []

    (sources / "acme" / "acme-manual.md").write_text(SOURCE.replace("300 W", "350 W"), encoding="utf-8")
    assert pdfgen.stale_pdfs(corpus, sources) == ["acme-manual"]
