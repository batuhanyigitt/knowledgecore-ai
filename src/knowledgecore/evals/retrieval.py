"""Vector baseline: macro recall and reciprocal rank on questions with visible evidence."""

from math import ceil
from statistics import mean
from time import perf_counter

import psycopg

from ..corpus import DocStatus, Role, can_read
from ..embed import PROFILES, Embedder, embedding_input, make_embedder
from ..embed.store import vector_literal
from ..ingest import ChunkSettings, MemoryStore, ingest_corpus
from ..rerank import CrossEncoder
from ..retrieval import passages, search, verified_embedder
from .golden import ChunkIndex, GoldenError, GoldenQuestion, check_golden, evidence_chunk_ids

K = 5


def score(expected: set[str], ranked: list[str]) -> tuple[float, float]:
    hits = [i for i, item in enumerate(ranked[:K], 1) if item in expected]
    return len(expected.intersection(ranked[:K])) / len(expected), 1 / hits[0] if hits else 0.0


def evaluate(
    conn: psycopg.Connection,
    questions: list[GoldenQuestion],
    index: ChunkIndex,
    *,
    hybrid: bool = False,
    rerank: bool = False,
) -> str:
    problems = check_golden(questions, index)
    if problems:
        raise GoldenError(str(problems[0]))
    if not any(q.evidence for q in questions):
        raise GoldenError("no answerable questions")
    client = verified_embedder(conn)
    return measure(conn, questions, index, client, hybrid, CrossEncoder() if rerank else None)


def measure(
    conn: psycopg.Connection,
    questions: list[GoldenQuestion],
    index: ChunkIndex,
    client: Embedder,
    hybrid: bool,
    encoder: CrossEncoder | None = None,
) -> str:
    by_language: dict[str, list[float]] = {}
    overhead = []
    misses = []
    scores = []
    elapsed = []
    unauthorized = 0
    checked = 0
    leaked = 0
    for q in questions:
        started = perf_counter()
        vector = client.embed([q.question]).vectors[0]
        ranked = search(
            conn, q.tenant, Role(q.role), vector, 10 if encoder else K, query=q.question if hybrid else None
        )
        hidden = set(evidence_chunk_ids(q, index, hidden=True))
        for key in ranked:
            doc = index.document(key.partition("#")[0])
            if (
                key in hidden
                or not doc
                or doc.tenant != q.tenant
                or not can_read(q.role, doc.access_level)
                or doc.status != DocStatus.ACTIVE
            ):
                leaked += 1
        if leaked:
            raise GoldenError(f"{q.id}: leaked chunks={leaked} before reranking")
        if q.kind == "unauthorized":
            unauthorized += 1
            checked += len(ranked)
        if encoder:
            stage = perf_counter()
            texts = passages(conn, q.tenant, Role(q.role), ranked)
            ranked = encoder.rank(q.question, texts)[:K]
            overhead.append((perf_counter() - stage) * 1000)
        elapsed.append((perf_counter() - started) * 1000)
        if q.evidence:
            result = score(set(evidence_chunk_ids(q, index)), ranked)
            scores.append(result)
            by_language.setdefault(q.language, []).append(result[0])
            if result[0] < 1:
                misses.append(q.id)
    overhead.sort()
    details = " ".join(f"{lang}({len(values)})={mean(values):.4f}" for lang, values in sorted(by_language.items()))
    if overhead:
        details += (
            f"\nrerank stage: p50={overhead[ceil(len(overhead) * 0.5) - 1]:.1f} ms "
            f"p95={overhead[ceil(len(overhead) * 0.95) - 1]:.1f} ms"
        )
    elapsed.sort()
    recall, mrr = map(mean, zip(*scores, strict=True))
    return (
        f"bge-m3: {len(questions)} questions, {len(scores)} answerable, 0 hidden hits\n"
        f"unauthorized questions={unauthorized}, candidates={checked}, leaked chunks={leaked}\n"
        f"recall@{K}={recall:.4f} MRR@{K}={mrr:.4f}\n"
        f"incomplete recall: {', '.join(misses) or 'none'}\n"
        f"recall@{K} by question language: {details}\n"
        f"total: p50={elapsed[ceil(len(elapsed) * 0.5) - 1]:.1f} ms "
        f"p95={elapsed[ceil(len(elapsed) * 0.95) - 1]:.1f} ms"
    )


def compare(conn: psycopg.Connection, questions: list[GoldenQuestion], index: ChunkIndex) -> str:
    """Use a dedicated autocommit session: the alternate chunks disappear on disconnect."""
    if not conn.autocommit or index.settings != ChunkSettings():
        raise GoldenError("comparison needs a fresh autocommit connection and default settings")
    reports = [
        f"{index.settings.name} vector\n{evaluate(conn, questions, index)}",
        f"{index.settings.name} hybrid\n{evaluate(conn, questions, index, hybrid=True)}",
    ]
    alt = ChunkIndex(index.corpus, ChunkSettings(max_chars=600))
    problems = check_golden(questions, alt)
    if problems:
        raise GoldenError(str(problems[0]))
    memory = MemoryStore()
    ingest_corpus(index.corpus.root, memory, settings=alt.settings)
    chunks = [c for group in memory.chunks.values() for c in group]
    client = make_embedder(PROFILES["bge-m3"])
    size = client.profile.batch_size
    conn.execute(
        "CREATE TEMP TABLE chunks AS SELECT id, tenant_id, doc_id, access_rank, status, language, heading, text,"
        " embedding_bge_m3 FROM chunks WITH NO DATA"
    )
    for offset in range(0, len(chunks), size):
        batch = chunks[offset : offset + size]
        inputs = [embedding_input(memory.documents[c.tenant_id, c.doc_id].title, c.heading, c.text) for c in batch]
        vectors = client.embed(inputs).vectors
        with conn.cursor().copy("COPY pg_temp.chunks FROM STDIN") as copy:
            for c, v in zip(batch, vectors, strict=True):
                copy.write_row(
                    (
                        c.id,
                        c.tenant_id,
                        c.doc_id,
                        c.access_rank,
                        c.status,
                        c.language,
                        c.heading,
                        c.text,
                        vector_literal(v),
                    )
                )
    conn.execute("CREATE INDEX ON pg_temp.chunks USING hnsw (embedding_bge_m3 vector_cosine_ops)")
    conn.execute("ANALYZE pg_temp.chunks")
    conn.execute("GRANT SELECT ON pg_temp.chunks TO kc_reader")
    for hybrid in (False, True):
        mode = "hybrid" if hybrid else "vector"
        result = measure(conn, questions, alt, client, hybrid)
        reports.append(f"{alt.settings.name} {mode} ({len(chunks)} chunks)\n{result}")
    return "\n\n".join(reports)
