"""Clean page text: titles, classification lines, running headers and footers removed; content kept."""

from datetime import date

import pytest
from conftest import REPO

from knowledgecore.corpus import AccessLevel, DocFormat, Document, canary_for, document_pages, load_corpus
from knowledgecore.ingest import extract_pages
from knowledgecore.ingest.parse import CANARY, PAGE_NUMBER, markdown_pages, pdf_pages, squash

CORPUS = load_corpus(REPO / "corpus")


def doc(fmt: DocFormat = DocFormat.PDF, access_level: AccessLevel = AccessLevel.INTERNAL) -> Document:
    return Document(
        id="acme-manual",
        tenant="acme",
        access_level=access_level,
        format=fmt,
        title="Kettle manual",
        doc_type="manual",
        language="en",
        version="1",
        effective_date=date(2026, 1, 1),
        canary=None if access_level is AccessLevel.PUBLIC else canary_for("acme-manual"),
    )


def test_markdown_loses_its_title_and_classification_line_and_keeps_the_rest() -> None:
    canary = canary_for("acme-manual")
    text = f"# Kettle manual\n\n> Internal · Ref {canary}\n\nUpdated 1 May 2026\n\n## Filling\n\nFill to MAX.\n"
    (page,) = markdown_pages(text, doc(DocFormat.MARKDOWN))
    assert page.number == 1
    assert page.text == "Updated 1 May 2026\n\n## Filling\n\nFill to MAX."


def test_pdf_header_and_footer_repeated_on_every_page_are_removed() -> None:
    canary = canary_for("acme-manual")
    raw = [
        f"Kettle manual\nTechnical data\nItem Value\nAcme Store Kettle manual\nInternal · Ref {canary} Page 1 of 2",
        f"Descaling\nItem Value\nUse citric acid.\nAcme Store Kettle manual\nInternal · Ref {canary} Page 2 of 2",
    ]
    pages = pdf_pages(raw, doc(), "Acme Store")
    assert [page.text for page in pages] == [
        "Kettle manual\nTechnical data\nItem Value",
        "Descaling\nItem Value\nUse citric acid.",
    ]


def test_a_line_repeated_in_the_middle_of_every_page_is_content_not_a_header() -> None:
    raw = [
        f"Intro {word}\nfirst {word}\nsecond {word}\nItem Value\nthird {word}\nfourth {word}\nFooter {n}"
        for n, word in ((1, "alpha"), (2, "beta"), (3, "gamma"))
    ]
    for page in pdf_pages(raw, doc(access_level=AccessLevel.PUBLIC), "Acme Store"):
        assert "Item Value" in page.text
        assert "Footer" not in page.text


def test_a_one_page_pdf_still_loses_its_known_header_and_page_number() -> None:
    raw = ["Kettle manual\nBody text.\nAcme Store Kettle manual\nPublic Page 1 of 1"]
    (page,) = pdf_pages(raw, doc(access_level=AccessLevel.PUBLIC), "Acme Store")
    assert page.text == "Kettle manual\nBody text."


@pytest.mark.parametrize("document", CORPUS.documents, ids=lambda d: d.id)
def test_committed_documents_come_out_clean(document: Document) -> None:
    pages = extract_pages(CORPUS, document)
    header = squash(f"{CORPUS.tenants[document.tenant].name} {document.title}")
    assert len(pages) == len(document_pages(CORPUS, document))
    for page in pages:
        assert page.text.strip(), f"page {page.number} is empty"
        assert not CANARY.search(page.text)
        for line in page.text.splitlines():
            assert not PAGE_NUMBER.search(line)
            assert squash(line) != header
        if document.format is DocFormat.MARKDOWN:
            assert f"# {document.title}" not in page.text


def test_pdf_content_survives_cleaning() -> None:
    first, second = extract_pages(CORPUS, CORPUS.get("lale-supplier-spec-uyku-crib"))
    assert first.text.startswith("Supplier specification: Lale Uyku 3-in-1 crib")
    assert "Unit cost 2,350 TRY" in first.text
    assert "Lot U-2607 shipped with 35 mm bolts without thread-lock" in squash(second.text)
