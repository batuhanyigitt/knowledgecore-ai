"""Ingestion rules, run against the in-memory store and (with KC_TEST_DATABASE_URL) PostgreSQL."""

from pathlib import Path

import pytest
from conftest import REPO, CorpusFactory, doc_entry, md_text

from knowledgecore.ingest import ChunkSettings, IngestError, IngestReport, Store, ingest_corpus, pending_changes

CORPUS = REPO / "corpus"
SOURCES = REPO / "corpus_src" / "pdf"


def ingest_tmp(root: Path, store: Store) -> IngestReport:
    """A small test corpus: valid, but without the shape rules (40+ documents, every level per tenant)."""
    return ingest_corpus(root, store, check_shape=False)


def test_a_second_run_writes_nothing_and_creates_no_duplicate_chunks(store: Store) -> None:
    first = ingest_corpus(CORPUS, store, sources=SOURCES)
    rows = store.chunk_rows()
    second = ingest_corpus(CORPUS, store, sources=SOURCES)

    assert (first.added, first.changed, first.unchanged) == (47, 0, 0)
    assert (second.added, second.changed, second.unchanged, second.removed) == (0, 0, 47, 0)
    assert (second.chunks_written, second.chunks_deleted) == (0, 0)
    assert store.chunk_rows() == rows
    assert len({row.id for row in rows}) == len(rows) == first.chunks_written
    assert all(stats.duplicate_chunks == 0 for stats in store.stats())
    assert pending_changes(CORPUS, store) == []


def test_chunks_copy_tenant_access_rank_and_status_from_their_document(store: Store) -> None:
    ingest_corpus(CORPUS, store, sources=SOURCES)
    rows = {row.id: row for row in store.chunk_rows()}
    assert rows["oakline-returns-policy#p1-c1"].access_rank == 0
    assert rows["oakline-goodwill-and-refunds#p1-c1"].access_rank == 1
    assert rows["lale-supplier-spec-uyku-crib#p2-c1"].access_rank == 2
    assert rows["lale-supplier-spec-uyku-crib#p2-c1"].tenant_id == "lale"
    old = [row for row in rows.values() if row.doc_id == "oakline-shipping-policy-2025"]
    assert old and all(row.status == "superseded" for row in old)


def test_a_changed_file_replaces_all_of_its_chunks(make_corpus: CorpusFactory, store: Store) -> None:
    entry = doc_entry("acme-returns")
    root = make_corpus([entry], files={"acme/public/acme-returns.md": md_text(entry, "Returns within 30 days.")})
    ingest_tmp(root, store)
    (root / "acme/public/acme-returns.md").write_text(md_text(entry, "Returns within 60 days."), encoding="utf-8")

    assert pending_changes(root, store) == ["change acme/acme-returns"]
    report = ingest_tmp(root, store)
    assert (report.changed, report.chunks_written, report.chunks_deleted) == (1, 1, 1)
    assert [row.text for row in store.chunk_rows()] == ["Returns within 60 days."]


def test_moving_a_document_to_a_stricter_level_updates_its_chunks_even_if_the_file_is_the_same(
    make_corpus: CorpusFactory, store: Store
) -> None:
    root = make_corpus([doc_entry("acme-refund-limits", "support_agent")])
    ingest_tmp(root, store)
    old_file = root / "acme/support_agent/acme-refund-limits.md"
    make_corpus([doc_entry("acme-refund-limits", "internal")])
    assert (root / "acme/internal/acme-refund-limits.md").read_bytes() == old_file.read_bytes()
    old_file.unlink()

    report = ingest_tmp(root, store)
    assert report.changed == 1
    assert {row.access_rank for row in store.chunk_rows()} == {2}


def test_a_document_dropped_from_the_manifest_is_removed_with_its_chunks(
    make_corpus: CorpusFactory, store: Store
) -> None:
    root = make_corpus([doc_entry("acme-a"), doc_entry("acme-b")])
    ingest_tmp(root, store)
    make_corpus([doc_entry("acme-a")])
    (root / "acme/public/acme-b.md").unlink()

    report = ingest_tmp(root, store)
    assert (report.removed, report.unchanged, report.chunks_deleted) == (1, 1, 1)
    assert {row.doc_id for row in store.chunk_rows()} == {"acme-a"}


def test_a_new_chunker_setting_chunks_every_document_again(store: Store) -> None:
    ingest_corpus(CORPUS, store, sources=SOURCES)
    report = ingest_corpus(CORPUS, store, sources=SOURCES, settings=ChunkSettings(max_chars=600, min_chars=100))
    assert report.changed == 47
    assert report.chunks_deleted > 0
    assert max(len(row.text) for row in store.chunk_rows()) <= 600


def test_one_tenant_can_be_ingested_without_touching_the_others(store: Store) -> None:
    ingest_corpus(CORPUS, store, sources=SOURCES)
    before = store.chunk_rows("lale")
    report = ingest_corpus(CORPUS, store, sources=SOURCES, tenants=["oakline"])
    assert report.tenants == ("oakline",)
    assert (report.documents_seen, report.unchanged, report.removed) == (16, 16, 0)
    assert store.chunk_rows("lale") == before


def test_an_invalid_corpus_is_refused_before_anything_is_written(make_corpus: CorpusFactory, store: Store) -> None:
    root = make_corpus([doc_entry("acme-secret", "internal", canary="KC-0000000000")])
    with pytest.raises(IngestError, match="canary must be"):
        ingest_tmp(root, store)
    assert store.chunk_rows() == []


def test_an_unknown_tenant_is_an_error(store: Store) -> None:
    with pytest.raises(IngestError, match="unknown tenant"):
        ingest_corpus(CORPUS, store, sources=SOURCES, tenants=["nope"])


def test_http_ingest_cannot_prune_a_missing_document(make_corpus: CorpusFactory) -> None:
    from knowledgecore.ingest import MemoryStore

    store = MemoryStore()
    root = make_corpus([doc_entry("acme-a"), doc_entry("acme-b")])
    ingest_tmp(root, store)
    make_corpus([doc_entry("acme-a")])
    (root / "acme/public/acme-b.md").unlink()
    with pytest.raises(IngestError, match="removal requires an operator"):
        ingest_corpus(root, store, check_shape=False, allow_removal=False)
    assert {row.doc_id for row in store.chunk_rows()} == {"acme-a", "acme-b"}
