"""Scoped vector and hybrid search under PostgreSQL row-level security."""

import re
from contextlib import nullcontext

import psycopg

from .access import Principal, reader
from .corpus import ACCESS_ORDER, CLEARANCE, Role
from .embed import INPUT_FORMAT, PROFILES, Embedder, EmbeddingError, EmbeddingStore, embedding_input, make_embedder
from .embed.clients import check_vectors
from .embed.store import vector_literal


def fuse(dense: list[str], lexical: list[str], k: int) -> list[str]:
    """Reciprocal rank fusion. Equal scores retain dense order, then lexical order."""
    scores: dict[str, float] = {}
    for ranking in (dense, lexical):
        for rank, item in enumerate(ranking, 1):
            scores[item] = scores.get(item, 0.0) + 1 / (60 + rank)
    return sorted(scores, key=scores.__getitem__, reverse=True)[:k]


def search(
    conn: psycopg.Connection,
    tenant: str,
    role: Role,
    vector: list[float],
    k: int = 5,
    *,
    query: str | None = None,
    language: str | None = None,
    doc_id: str | None = None,
) -> list[str]:
    """Return up to k active chunk IDs in cosine or hybrid order within one principal's scope."""
    if type(k) is not int or not 1 <= k <= 100 or not tenant.strip():
        raise ValueError("expected a tenant and k between 1 and 100")
    if query is not None and (not query.strip() or len(query) > 2000):
        raise ValueError("expected 1 to 2000 characters of search text")
    if language is not None and not re.fullmatch("[a-z]{2}", language):
        raise ValueError("expected a two-letter document language")
    if doc_id is not None and not re.fullmatch("[a-z0-9-]{1,128}", doc_id):
        raise ValueError("invalid document ID")
    terms = re.findall(r"\w+", query or "")[:64]
    depth = max(k, 20) if terms else k
    ceiling = ACCESS_ORDER.index(CLEARANCE[Role(role)])
    check_vectors([vector], 1, PROFILES["bge-m3"])
    with reader(conn, tenant, role):
        conn.execute("SET LOCAL hnsw.iterative_scan = strict_order")
        rows = conn.execute(
            "SELECT id FROM chunks WHERE tenant_id = %s AND access_rank <= %s AND status = 'active'"
            " AND language = COALESCE(%s::text, language) AND doc_id = COALESCE(%s::text, doc_id)"
            " AND embedding_bge_m3 IS NOT NULL ORDER BY embedding_bge_m3 <=> %s::vector LIMIT %s",
            (tenant, ceiling, language, doc_id, vector_literal(vector), depth),
        ).fetchall()
        dense = [row[0] for row in rows]
        if not terms:
            return dense
        lexical = conn.execute(
            """
            WITH scoped AS (
                SELECT id, heading, text,
                    CASE language WHEN 'en' THEN 'english' WHEN 'de' THEN 'german'
                         WHEN 'tr' THEN 'turkish' ELSE 'simple' END::regconfig AS config
                FROM chunks WHERE tenant_id = %s AND access_rank <= %s AND status = 'active'
                  AND language = COALESCE(%s::text, language) AND doc_id = COALESCE(%s::text, doc_id)
            ), candidates AS (
                SELECT id, to_tsvector(config, heading || ' ' || text) AS doc,
                       websearch_to_tsquery(config, %s) AS q FROM scoped
            )
            SELECT id FROM candidates WHERE doc @@ q ORDER BY ts_rank_cd(doc, q) DESC, id LIMIT %s
            """,
            (tenant, ceiling, language, doc_id, " OR ".join(terms), depth),
        ).fetchall()
    return fuse(dense, [row[0] for row in lexical], k)


def verified_embedder(conn: psycopg.Connection, principal: Principal | None = None) -> Embedder:
    profile = PROFILES["bge-m3"]
    store = EmbeddingStore(conn)
    with reader(conn, principal.tenant, principal.role) if principal else nullcontext():
        model = store.stored_model(profile)
        filled, total = store.coverage(profile)
    if not model or not total or filled != total:
        raise EmbeddingError("incomplete bge-m3 index: check make embed-status")
    client = make_embedder(profile)
    if (model.model, model.dimensions, model.input_format, model.version) != (
        profile.model,
        profile.dimensions,
        INPUT_FORMAT,
        client.model_version(),
    ):
        raise EmbeddingError("bge-m3 model or input format differs from the index")
    return client


def passages(conn: psycopg.Connection, tenant: str, role: Role, ranked: list[str]) -> dict[str, str]:
    """Fetch only active, readable passages in the original retrieval order."""
    with reader(conn, tenant, role):
        rows = conn.execute(
            "SELECT id, heading, text FROM chunks WHERE tenant_id = %s AND access_rank <= %s"
            " AND status = 'active' AND id = ANY(%s) LIMIT 10",
            (tenant, ACCESS_ORDER.index(CLEARANCE[role]), ranked),
        ).fetchall()
    texts = {item: embedding_input("", heading, text) for item, heading, text in rows}
    if set(texts) != set(ranked):
        raise EmbeddingError("candidate scope changed during retrieval")
    return {item: texts[item] for item in ranked}
