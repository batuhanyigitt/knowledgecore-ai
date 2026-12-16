"""Embeddings in PostgreSQL with pgvector: complete, idempotent, version-aware, dimension-checked, indexed."""

from collections.abc import Iterator

import psycopg
import pytest
from conftest import REPO, CorpusFactory, doc_entry, md_text
from fakes import HashEmbedder

from knowledgecore.cli import main
from knowledgecore.embed import PROFILES, EmbeddingError, EmbeddingStore, embed_chunks, embedding_input
from knowledgecore.embed.store import vector_literal
from knowledgecore.ingest import ingest_corpus
from knowledgecore.ingest.postgres import PostgresStore

pytestmark = pytest.mark.db

CORPUS = REPO / "corpus"
SOURCES = REPO / "corpus_src" / "pdf"
BGE = PROFILES["bge-m3"]


@pytest.fixture
def store(pg_conninfo: str) -> Iterator[PostgresStore]:
    with PostgresStore(pg_conninfo) as postgres:
        yield postgres


def test_every_chunk_gets_a_vector_and_a_second_run_embeds_nothing(store: PostgresStore) -> None:
    ingest_corpus(CORPUS, store, sources=SOURCES)
    embeddings = EmbeddingStore(store.conn)
    first = embed_chunks(embeddings, HashEmbedder(BGE))
    second = embed_chunks(embeddings, HashEmbedder(BGE))

    assert first.embedded == first.total == first.with_vector > 0
    assert (second.embedded, second.batches, second.cleared) == (0, 0, 0)
    assert second.with_vector == second.total
    assert embeddings.stored_dimensions(BGE) == [1024]
    assert embeddings.coverage(PROFILES["openai-3-small"]) == (0, first.total)


def test_only_the_chunks_of_a_changed_document_are_embedded_again(
    make_corpus: CorpusFactory, store: PostgresStore
) -> None:
    entry = doc_entry("acme-returns")
    root = make_corpus([entry, doc_entry("acme-shipping")])
    ingest_corpus(root, store, check_shape=False)
    embeddings = EmbeddingStore(store.conn)
    assert embed_chunks(embeddings, HashEmbedder(BGE)).embedded == 2

    (root / "acme/public/acme-returns.md").write_text(md_text(entry, "Returns within 60 days."), encoding="utf-8")
    ingest_corpus(root, store, check_shape=False)
    embedder = HashEmbedder(BGE)
    report = embed_chunks(embeddings, embedder)
    assert report.embedded == 1
    assert embedder.calls == [[embedding_input(entry["title"], "", "Returns within 60 days.")]]


def test_a_new_model_version_embeds_everything_again(store: PostgresStore) -> None:
    ingest_corpus(CORPUS, store, sources=SOURCES, tenants=["oakline"])
    embeddings = EmbeddingStore(store.conn)
    first = embed_chunks(embeddings, HashEmbedder(BGE, version="digest-1"))
    report = embed_chunks(embeddings, HashEmbedder(BGE, version="digest-2"))
    assert report.cleared == report.embedded == first.total
    assert embeddings.stored_model(BGE).version == "digest-2"  # type: ignore[union-attr]


def test_a_vector_of_the_wrong_length_never_reaches_the_column(store: PostgresStore) -> None:
    ingest_corpus(CORPUS, store, sources=SOURCES, tenants=["oakline"])
    embeddings = EmbeddingStore(store.conn)
    with pytest.raises(EmbeddingError, match="expected 1024 dimensions, got 768"):
        embed_chunks(embeddings, HashEmbedder(BGE, dimensions=768))
    assert embeddings.coverage(BGE)[0] == 0
    # And if a bug got past the check, the typed column would refuse it.
    with pytest.raises(psycopg.errors.DataException, match="expected 1024 dimensions"):
        store.conn.execute("UPDATE chunks SET embedding_bge_m3 = %s::vector", (vector_literal([0.1, 0.2, 0.3]),))


def test_the_hnsw_index_answers_nearest_neighbour_queries(store: PostgresStore) -> None:
    ingest_corpus(CORPUS, store, sources=SOURCES, tenants=["lale"])
    embeddings = EmbeddingStore(store.conn)
    embedder = HashEmbedder(BGE)
    embed_chunks(embeddings, embedder)
    title, heading, text = store.conn.execute(
        "SELECT d.title, c.heading, c.text FROM chunks c JOIN documents d USING (tenant_id, doc_id)"
        " WHERE c.id = 'lale-faq#p1-c1'"
    ).fetchone()  # type: ignore[misc]
    query = vector_literal(embedder.vector(embedding_input(title, heading, text)))
    nearest = "SELECT id FROM chunks ORDER BY embedding_bge_m3 <=> %s::vector LIMIT 3"
    with store.conn.transaction():
        store.conn.execute("SET LOCAL enable_seqscan = off")
        plan = "\n".join(row[0] for row in store.conn.execute(f"EXPLAIN {nearest}", (query,)))
        top = [row[0] for row in store.conn.execute(nearest, (query,))]
    assert "chunks_embedding_bge_m3" in plan
    assert top[0] == "lale-faq#p1-c1"
    assert embeddings.has_hnsw_index(BGE)


def test_pgvector_is_new_enough_for_iterative_index_scans(store: PostgresStore) -> None:
    version = EmbeddingStore(store.conn).pgvector_version()
    assert version is not None
    assert tuple(int(part) for part in version.split(".")[:2]) >= (0, 8)
    with store.conn.transaction():
        store.conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")


def test_a_second_run_at_the_same_time_is_refused(pg_conninfo: str, store: PostgresStore) -> None:
    ingest_corpus(CORPUS, store, sources=SOURCES, tenants=["oakline"])
    holder = EmbeddingStore(store.conn)
    assert holder.try_lock(BGE)
    try:
        with PostgresStore(pg_conninfo) as other, pytest.raises(EmbeddingError, match="in progress"):
            embed_chunks(EmbeddingStore(other.conn), HashEmbedder(BGE))
    finally:
        holder.unlock(BGE)


def test_cli_status_shows_vectors_dimensions_and_indexes(
    pg_conninfo: str, store: PostgresStore, capsys: pytest.CaptureFixture[str]
) -> None:
    ingest_corpus(CORPUS, store, sources=SOURCES)
    embed_chunks(EmbeddingStore(store.conn), HashEmbedder(BGE))
    assert main(["embed", "--status", "--database-url", pg_conninfo]) == 0
    out = capsys.readouterr().out
    total = store.conn.execute("SELECT count(*) FROM chunks").fetchone()[0]  # type: ignore[index]
    bge_row = next(line for line in out.splitlines() if line.startswith("bge-m3"))
    assert f"{total}/{total}" in bge_row and "1024" in bge_row and "hnsw" in bge_row
    version = EmbeddingStore(store.conn).pgvector_version()
    assert version is not None
    assert f"pgvector {version}" in out.splitlines()


def test_search_scopes_candidates_before_ranking(store: PostgresStore) -> None:
    from knowledgecore.corpus import Role
    from knowledgecore.retrieval import search

    ingest_corpus(CORPUS, store, sources=SOURCES)
    embedder = HashEmbedder(BGE)
    embed_chunks(EmbeddingStore(store.conn), embedder)
    vector = embedder.vector("returns")
    for role, ceiling in [(Role.CUSTOMER, 0), (Role.SUPPORT_AGENT, 1), (Role.STAFF, 2)]:
        expected = store.conn.execute(
            "SELECT id FROM chunks WHERE tenant_id = 'oakline' AND status = 'active' AND access_rank <= %s",
            (ceiling,),
        ).fetchall()
        assert expected
        assert set(search(store.conn, "oakline", role, vector, 100)) == {row[0] for row in expected}
    assert search(store.conn, "unknown", Role.STAFF, vector) == []
    with pytest.raises(ValueError, match="between"):
        search(store.conn, "oakline", Role.STAFF, vector, 0)


def test_hybrid_search_filters_both_rankings(store: PostgresStore) -> None:
    from knowledgecore.corpus import Role
    from knowledgecore.retrieval import search

    ingest_corpus(CORPUS, store, sources=SOURCES)
    embedder = HashEmbedder(BGE)
    embed_chunks(EmbeddingStore(store.conn), embedder)
    vector = embedder.vector("returns")
    query = "goodwill freight order return shipping payment"
    ranked = search(store.conn, "oakline", Role.CUSTOMER, vector, 100, query=query)
    expected = store.conn.execute(
        "SELECT id FROM chunks WHERE tenant_id = 'oakline' AND status = 'active' AND access_rank = 0"
    ).fetchall()
    assert ranked and len(ranked) == len(set(ranked))
    assert set(ranked) == {row[0] for row in expected}
    with pytest.raises(ValueError, match="characters"):
        search(store.conn, "oakline", Role.CUSTOMER, vector, query=" ")


def test_metadata_filters_intersect_with_scope(store: PostgresStore) -> None:
    from knowledgecore.corpus import Role
    from knowledgecore.retrieval import search

    ingest_corpus(CORPUS, store, sources=SOURCES)
    embedder = HashEmbedder(BGE)
    embed_chunks(EmbeddingStore(store.conn), embedder)
    vector = embedder.vector("orders")
    for query in (None, "orders payment"):
        def filtered(doc: str, language: str, query: str | None = query) -> list[str]:
            return search(store.conn, "oakline", Role.CUSTOMER, vector, query=query, doc_id=doc, language=language)

        hits = filtered("oakline-faq", "en")
        assert hits and all(item.startswith("oakline-faq#") for item in hits)
        assert not filtered("oakline-faq", "tr")
        assert not filtered("lale-faq", "en")
        assert not filtered("oakline-goodwill-and-refunds", "en")
        with pytest.raises(ValueError, match="language"):
            filtered("oakline-faq", "eng")
