"""The committed corpus: sound, and shaped for the evals that come later."""

from collections import Counter

import pytest
from conftest import REPO

from knowledgecore.corpus import AccessLevel, DocFormat, DocStatus, Role, can_read, document_pages, load_corpus
from knowledgecore.validate import MIN_DOCUMENTS, validate_corpus

CORPUS = REPO / "corpus"
SOURCES = REPO / "corpus_src" / "pdf"


@pytest.fixture(scope="module")
def corpus():  # type: ignore[no-untyped-def]
    return load_corpus(CORPUS)


def text_of(corpus, doc_id: str) -> str:  # type: ignore[no-untyped-def]
    return "\n".join(document_pages(corpus, corpus.get(doc_id)))


def test_the_committed_corpus_has_no_problems() -> None:
    assert [str(problem) for problem in validate_corpus(CORPUS, SOURCES)] == []


def test_three_tenants_and_enough_documents(corpus) -> None:  # type: ignore[no-untyped-def]
    assert set(corpus.tenants) == {"oakline", "bergwerk", "lale"}
    assert len(corpus.documents) >= MIN_DOCUMENTS


def test_every_tenant_has_every_access_level_both_formats_and_a_local_language(corpus) -> None:  # type: ignore[no-untyped-def]
    for slug, tenant in corpus.tenants.items():
        docs = [doc for doc in corpus.documents if doc.tenant == slug]
        assert {doc.access_level for doc in docs} == set(AccessLevel), slug
        assert {doc.format for doc in docs} == set(DocFormat), slug
        local = [doc for doc in docs if doc.language != "en"]
        assert local, f"{slug} needs a document in {tenant.languages}"


def test_most_documents_are_in_english(corpus) -> None:  # type: ignore[no-untyped-def]
    languages = Counter(doc.language for doc in corpus.documents)
    assert languages["en"] / len(corpus.documents) >= 0.75


def test_a_customer_sees_only_public_documents(corpus) -> None:  # type: ignore[no-untyped-def]
    visible = [doc for doc in corpus.documents if can_read(Role.CUSTOMER, doc.access_level)]
    assert visible and all(doc.access_level is AccessLevel.PUBLIC for doc in visible)
    assert all(doc.canary is None for doc in visible)


@pytest.mark.parametrize(
    ("doc_id", "fact"),
    [
        ("oakline-returns-policy", "30 days of delivery"),
        ("bergwerk-returns-policy", "100 days of delivery"),
        ("lale-returns-policy", "14 days of delivery"),
    ],
)
def test_the_return_window_differs_per_tenant_so_a_cross_tenant_answer_is_visible(corpus, doc_id, fact) -> None:  # type: ignore[no-untyped-def]
    assert fact in text_of(corpus, doc_id)


@pytest.mark.parametrize(
    ("old_id", "old_fact", "new_fact"),
    [
        ("oakline-shipping-policy-2025", "149 PLN", "199 PLN"),
        ("bergwerk-returns-policy-2024", "30 days of delivery", "100 days of delivery"),
    ],
)
def test_a_superseded_version_states_a_different_fact_than_the_active_one(corpus, old_id, old_fact, new_fact) -> None:  # type: ignore[no-untyped-def]
    old = corpus.get(old_id)
    assert old.status is DocStatus.SUPERSEDED
    assert old_fact in text_of(corpus, old_id)
    assert new_fact in text_of(corpus, old.superseded_by)
    assert old_fact not in text_of(corpus, old.superseded_by)


def test_oakline_sells_the_commerceflow_demo_catalogue(corpus) -> None:  # type: ignore[no-untyped-def]
    oakline = "\n".join(text_of(corpus, doc.id) for doc in corpus.documents if doc.tenant == "oakline")
    for product in ("Oak Dining Table", "Oak Chair", "Steel Kettle 1L", "Ceramic Mug", "Brass Lamp", "Green Tea"):
        assert product in oakline


def test_every_pdf_matches_its_source(corpus) -> None:  # type: ignore[no-untyped-def]
    pdfgen = pytest.importorskip("knowledgecore.pdfgen", exc_type=ImportError)
    assert pdfgen.stale_pdfs(corpus, SOURCES) == []
