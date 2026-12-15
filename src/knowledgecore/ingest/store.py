"""Where ingestion writes: the contract, the records, and an in-memory store for tests.

``PostgresStore`` (``ingest/postgres.py``) is the real one; ``MemoryStore`` behaves the same so the
pipeline's rules can be tested without a database. The same tests run against both.
"""

from __future__ import annotations

import threading
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from enum import StrEnum
from typing import Protocol

from ..corpus import ACCESS_ORDER, AccessLevel, DocFormat, DocStatus
from .chunk import Chunk


class Outcome(StrEnum):
    ADDED = "added"
    CHANGED = "changed"
    UNCHANGED = "unchanged"


@dataclass(frozen=True)
class DocumentRecord:
    tenant_id: str
    doc_id: str
    title: str
    access_level: AccessLevel
    format: DocFormat
    language: str
    doc_type: str
    version: str
    effective_date: date
    status: DocStatus
    superseded_by: str | None
    valid_until: date | None
    canary: str | None
    source_path: str
    checksum: str
    fingerprint: str
    chunker: str
    page_count: int

    @property
    def access_rank(self) -> int:
        return ACCESS_ORDER.index(self.access_level)


@dataclass(frozen=True)
class StoredChunk:
    """A chunk as stored, with the copies of its document's tenant, access rank, status and language."""

    id: str
    tenant_id: str
    doc_id: str
    access_rank: int
    status: str
    language: str
    page: int
    ordinal: int
    heading: str
    text: str
    content_hash: str


@dataclass(frozen=True)
class WriteResult:
    outcome: Outcome
    chunks_written: int = 0
    chunks_deleted: int = 0


@dataclass(frozen=True)
class TenantStats:
    tenant_id: str
    documents: int
    superseded: int
    chunks: int
    duplicate_chunks: int


@dataclass
class IngestReport:
    started_at: datetime
    tenants: tuple[str, ...]
    chunker: str
    documents_seen: int = 0
    added: int = 0
    changed: int = 0
    unchanged: int = 0
    removed: int = 0
    chunks_written: int = 0
    chunks_deleted: int = 0

    def count(self, result: WriteResult) -> None:
        setattr(self, result.outcome.value, getattr(self, result.outcome.value) + 1)
        self.chunks_written += result.chunks_written
        self.chunks_deleted += result.chunks_deleted

    def summary(self) -> str:
        return (
            f"{self.documents_seen} documents in {len(self.tenants)} tenant(s): {self.added} added, "
            f"{self.changed} changed, {self.unchanged} unchanged, {self.removed} removed; "
            f"chunks: {self.chunks_written} written, {self.chunks_deleted} deleted"
        )


def stored_chunks(doc: DocumentRecord, chunks: Sequence[Chunk]) -> list[StoredChunk]:
    return [
        StoredChunk(
            id=chunk.id,
            tenant_id=doc.tenant_id,
            doc_id=doc.doc_id,
            access_rank=doc.access_rank,
            status=doc.status.value,
            language=doc.language,
            page=chunk.page,
            ordinal=chunk.ordinal,
            heading=chunk.heading,
            text=chunk.text,
            content_hash=chunk.content_hash,
        )
        for chunk in chunks
    ]


class Store(Protocol):
    def ensure_tenant(self, slug: str, name: str) -> None: ...

    def fingerprints(self, tenant_id: str) -> dict[str, str]:
        """doc_id -> fingerprint of every stored document of the tenant."""
        ...

    def put_document(self, doc: DocumentRecord, chunks: Sequence[Chunk]) -> WriteResult:
        """Writes the document and replaces its chunks in one step, unless the fingerprint is unchanged."""
        ...

    def remove_documents(self, tenant_id: str, doc_ids: Collection[str]) -> tuple[int, int]:
        """Deletes documents and their chunks; returns (documents, chunks) deleted."""
        ...

    def record_run(self, report: IngestReport) -> None: ...

    def chunk_rows(self, tenant_id: str | None = None) -> list[StoredChunk]: ...

    def stats(self) -> list[TenantStats]: ...


class MemoryStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.tenants: dict[str, str] = {}
        self.documents: dict[tuple[str, str], DocumentRecord] = {}
        self.chunks: dict[tuple[str, str], list[StoredChunk]] = {}
        self.runs: list[IngestReport] = []

    def ensure_tenant(self, slug: str, name: str) -> None:
        with self._lock:
            self.tenants[slug] = name

    def fingerprints(self, tenant_id: str) -> dict[str, str]:
        with self._lock:
            return {doc_id: doc.fingerprint for (tenant, doc_id), doc in self.documents.items() if tenant == tenant_id}

    def put_document(self, doc: DocumentRecord, chunks: Sequence[Chunk]) -> WriteResult:
        key = (doc.tenant_id, doc.doc_id)
        with self._lock:
            if doc.tenant_id not in self.tenants:
                raise KeyError(f"unknown tenant {doc.tenant_id}")
            old = self.documents.get(key)
            if old is not None and old.fingerprint == doc.fingerprint:
                return WriteResult(Outcome.UNCHANGED)
            deleted = len(self.chunks.get(key, []))
            self.documents[key] = doc
            self.chunks[key] = stored_chunks(doc, chunks)
            return WriteResult(Outcome.ADDED if old is None else Outcome.CHANGED, len(chunks), deleted)

    def remove_documents(self, tenant_id: str, doc_ids: Collection[str]) -> tuple[int, int]:
        with self._lock:
            documents = chunks = 0
            for doc_id in doc_ids:
                if self.documents.pop((tenant_id, doc_id), None) is not None:
                    documents += 1
                    chunks += len(self.chunks.pop((tenant_id, doc_id), []))
            return documents, chunks

    def record_run(self, report: IngestReport) -> None:
        with self._lock:
            self.runs.append(replace(report))

    def chunk_rows(self, tenant_id: str | None = None) -> list[StoredChunk]:
        with self._lock:
            rows = [c for (tenant, _), chunks in self.chunks.items() if tenant_id in (None, tenant) for c in chunks]
        return sorted(rows, key=lambda c: (c.tenant_id, c.doc_id, c.page, c.ordinal))

    def stats(self) -> list[TenantStats]:
        out = []
        for tenant_id in sorted(self.tenants):
            docs = [doc for (tenant, _), doc in self.documents.items() if tenant == tenant_id]
            rows = self.chunk_rows(tenant_id)
            distinct = {(c.doc_id, c.page, c.content_hash) for c in rows}
            out.append(
                TenantStats(
                    tenant_id=tenant_id,
                    documents=len(docs),
                    superseded=sum(doc.status is DocStatus.SUPERSEDED for doc in docs),
                    chunks=len(rows),
                    duplicate_chunks=len(rows) - len(distinct),
                )
            )
        return out
