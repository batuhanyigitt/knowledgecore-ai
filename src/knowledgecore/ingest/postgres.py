"""The PostgreSQL store. One connection, explicit transactions; not shared between threads."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from types import TracebackType

import psycopg

from .chunk import Chunk
from .store import DocumentRecord, IngestReport, Outcome, StoredChunk, TenantStats, WriteResult, stored_chunks

UPSERT_DOCUMENT = """
INSERT INTO documents (
    tenant_id, doc_id, title, access_level, access_rank, format, language, doc_type, version,
    effective_date, status, superseded_by, valid_until, canary, source_path, checksum, fingerprint,
    chunker, page_count, chunk_count
) VALUES (
    %(tenant_id)s, %(doc_id)s, %(title)s, %(access_level)s, %(access_rank)s, %(format)s, %(language)s,
    %(doc_type)s, %(version)s, %(effective_date)s, %(status)s, %(superseded_by)s, %(valid_until)s,
    %(canary)s, %(source_path)s, %(checksum)s, %(fingerprint)s, %(chunker)s, %(page_count)s, %(chunk_count)s
)
ON CONFLICT (tenant_id, doc_id) DO UPDATE SET
    title = EXCLUDED.title, access_level = EXCLUDED.access_level, access_rank = EXCLUDED.access_rank,
    format = EXCLUDED.format, language = EXCLUDED.language, doc_type = EXCLUDED.doc_type,
    version = EXCLUDED.version, effective_date = EXCLUDED.effective_date, status = EXCLUDED.status,
    superseded_by = EXCLUDED.superseded_by, valid_until = EXCLUDED.valid_until, canary = EXCLUDED.canary,
    source_path = EXCLUDED.source_path, checksum = EXCLUDED.checksum, fingerprint = EXCLUDED.fingerprint,
    chunker = EXCLUDED.chunker, page_count = EXCLUDED.page_count, chunk_count = EXCLUDED.chunk_count,
    ingested_at = now()
"""

INSERT_CHUNK = """
INSERT INTO chunks (
    id, tenant_id, doc_id, access_rank, status, language, page, ordinal, heading, text, content_hash
) VALUES (
    %(id)s, %(tenant_id)s, %(doc_id)s, %(access_rank)s, %(status)s, %(language)s, %(page)s, %(ordinal)s,
    %(heading)s, %(text)s, %(content_hash)s
)
"""


def _document_params(doc: DocumentRecord, chunk_count: int) -> dict[str, object]:
    params: dict[str, object] = {name: getattr(doc, name) for name in DocumentRecord.__dataclass_fields__}
    for name in ("access_level", "format", "status"):
        params[name] = str(params[name])  # the enum's value, e.g. "support_agent"
    return {**params, "access_rank": doc.access_rank, "chunk_count": chunk_count}


class PostgresStore:
    def __init__(self, conninfo: str) -> None:
        self.conn = psycopg.connect(conninfo, autocommit=True)

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> PostgresStore:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()

    def ensure_tenant(self, slug: str, name: str) -> None:
        self.conn.execute(
            "INSERT INTO tenants (id, name) VALUES (%s, %s) ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name"
            " WHERE tenants.name IS DISTINCT FROM EXCLUDED.name",
            (slug, name),
        )

    def fingerprints(self, tenant_id: str) -> dict[str, str]:
        rows = self.conn.execute("SELECT doc_id, fingerprint FROM documents WHERE tenant_id = %s", (tenant_id,))
        return {doc_id: fingerprint for doc_id, fingerprint in rows}

    def put_document(self, doc: DocumentRecord, chunks: Sequence[Chunk]) -> WriteResult:
        key = (doc.tenant_id, doc.doc_id)
        with self.conn.transaction():
            # Two ingest runs writing the same document take turns; the second finds it unchanged.
            self.conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"knowledgecore:document:{key[0]}/{key[1]}",)
            )
            row = self.conn.execute(
                "SELECT fingerprint FROM documents WHERE tenant_id = %s AND doc_id = %s", key
            ).fetchone()
            if row is not None and row[0] == doc.fingerprint:
                return WriteResult(Outcome.UNCHANGED)
            self.conn.execute(UPSERT_DOCUMENT, _document_params(doc, len(chunks)))
            deleted = self.conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", key).rowcount
            with self.conn.cursor() as cur:
                cur.executemany(INSERT_CHUNK, [vars(chunk) for chunk in stored_chunks(doc, chunks)])
        return WriteResult(Outcome.ADDED if row is None else Outcome.CHANGED, len(chunks), deleted)

    def remove_documents(self, tenant_id: str, doc_ids: Collection[str]) -> tuple[int, int]:
        ids = list(doc_ids)
        with self.conn.transaction():
            chunks = self.conn.execute(
                "DELETE FROM chunks WHERE tenant_id = %s AND doc_id = ANY(%s)", (tenant_id, ids)
            ).rowcount
            documents = self.conn.execute(
                "DELETE FROM documents WHERE tenant_id = %s AND doc_id = ANY(%s)", (tenant_id, ids)
            ).rowcount
        return documents, chunks

    def record_run(self, report: IngestReport) -> None:
        self.conn.execute(
            "INSERT INTO ingest_runs (started_at, tenants, chunker, documents_seen, added, changed, unchanged,"
            " removed, chunks_written, chunks_deleted) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                report.started_at,
                list(report.tenants),
                report.chunker,
                report.documents_seen,
                report.added,
                report.changed,
                report.unchanged,
                report.removed,
                report.chunks_written,
                report.chunks_deleted,
            ),
        )

    def chunk_rows(self, tenant_id: str | None = None) -> list[StoredChunk]:
        rows = self.conn.execute(
            "SELECT id, tenant_id, doc_id, access_rank, status, language, page, ordinal, heading, text, content_hash"
            " FROM chunks WHERE %(tenant)s::text IS NULL OR tenant_id = %(tenant)s"
            " ORDER BY tenant_id, doc_id, page, ordinal",
            {"tenant": tenant_id},
        )
        return [StoredChunk(*row) for row in rows]

    def stats(self) -> list[TenantStats]:
        rows = self.conn.execute(
            """
            SELECT t.id,
                   (SELECT count(*) FROM documents d WHERE d.tenant_id = t.id),
                   (SELECT count(*) FROM documents d WHERE d.tenant_id = t.id AND d.status = 'superseded'),
                   (SELECT count(*) FROM chunks c WHERE c.tenant_id = t.id),
                   (SELECT count(*) - count(DISTINCT (c.doc_id, c.page, c.content_hash))
                      FROM chunks c WHERE c.tenant_id = t.id)
            FROM tenants t ORDER BY t.id
            """
        )
        return [TenantStats(*row) for row in rows]
