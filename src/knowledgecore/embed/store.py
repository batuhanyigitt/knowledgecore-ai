"""The embedding columns of ``chunks`` in PostgreSQL.

Column names come from ``PROFILES`` only and are quoted with ``psycopg.sql.Identifier``; nothing a caller
types ends up in SQL.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import psycopg
from psycopg import sql

from .profiles import EmbeddingProfile


@dataclass(frozen=True)
class StoredModel:
    provider: str
    model: str
    dimensions: int
    version: str
    input_format: str


@dataclass(frozen=True)
class PendingChunk:
    id: str
    title: str
    heading: str
    text: str


def vector_literal(values: Sequence[float]) -> str:
    return "[" + ",".join(repr(float(value)) for value in values) + "]"


class EmbeddingStore:
    """Works on the connection of a ``PostgresStore``: ``EmbeddingStore(store.conn)``."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn

    def try_lock(self, profile: EmbeddingProfile) -> bool:
        row = self.conn.execute(
            "SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", (f"knowledgecore:embed:{profile.name}",)
        ).fetchone()
        return bool(row and row[0])

    def unlock(self, profile: EmbeddingProfile) -> None:
        self.conn.execute(
            "SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (f"knowledgecore:embed:{profile.name}",)
        )

    def stored_model(self, profile: EmbeddingProfile) -> StoredModel | None:
        row = self.conn.execute(
            "SELECT provider, model, dimensions, version, input_format FROM embedding_models WHERE profile = %s",
            (profile.name,),
        ).fetchone()
        return StoredModel(*row) if row else None

    def save_model(self, profile: EmbeddingProfile, version: str, input_format: str) -> None:
        self.conn.execute(
            "INSERT INTO embedding_models (profile, provider, model, dimensions, version, input_format)"
            " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (profile) DO UPDATE SET provider = EXCLUDED.provider,"
            " model = EXCLUDED.model, dimensions = EXCLUDED.dimensions, version = EXCLUDED.version,"
            " input_format = EXCLUDED.input_format, updated_at = now()",
            (profile.name, profile.provider, profile.model, profile.dimensions, version, input_format),
        )

    def clear(self, profile: EmbeddingProfile) -> int:
        column = sql.Identifier(profile.column)
        query = sql.SQL("UPDATE chunks SET {col} = NULL WHERE {col} IS NOT NULL").format(col=column)
        return self.conn.execute(query).rowcount

    def pending(self, profile: EmbeddingProfile, limit: int) -> list[PendingChunk]:
        query = sql.SQL(
            "SELECT c.id, d.title, c.heading, c.text FROM chunks c"
            " JOIN documents d ON d.tenant_id = c.tenant_id AND d.doc_id = c.doc_id"
            " WHERE c.{col} IS NULL ORDER BY c.id LIMIT %s"
        ).format(col=sql.Identifier(profile.column))
        return [PendingChunk(*row) for row in self.conn.execute(query, (limit,))]

    def save_vectors(self, profile: EmbeddingProfile, items: Sequence[tuple[str, Sequence[float]]]) -> None:
        query = sql.SQL("UPDATE chunks SET {col} = %s::vector WHERE id = %s").format(
            col=sql.Identifier(profile.column)
        )
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.executemany(query, [(vector_literal(vector), chunk_id) for chunk_id, vector in items])

    def coverage(self, profile: EmbeddingProfile) -> tuple[int, int]:
        """(chunks with a vector, all chunks)."""
        query = sql.SQL("SELECT count({col}), count(*) FROM chunks").format(col=sql.Identifier(profile.column))
        row = self.conn.execute(query).fetchone()
        return (int(row[0]), int(row[1])) if row else (0, 0)

    def stored_dimensions(self, profile: EmbeddingProfile) -> list[int]:
        """Every distinct vector length in the column: one value, the profile's, when all is well."""
        query = sql.SQL(
            "SELECT DISTINCT vector_dims({col}) FROM chunks WHERE {col} IS NOT NULL ORDER BY 1"
        ).format(col=sql.Identifier(profile.column))
        return [int(row[0]) for row in self.conn.execute(query)]

    def has_hnsw_index(self, profile: EmbeddingProfile) -> bool:
        row = self.conn.execute(
            "SELECT count(*) FROM pg_indexes WHERE schemaname = current_schema() AND tablename = 'chunks'"
            " AND indexdef LIKE '%%USING hnsw%%' AND indexdef LIKE %s",
            (f"%({profile.column} %",),
        ).fetchone()
        return bool(row and row[0])

    def pgvector_version(self) -> str | None:
        row = self.conn.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'").fetchone()
        return str(row[0]) if row else None
