"""Corpus to store: validate, then write only what changed.

A document's fingerprint covers its file (SHA-256), its manifest entry and the chunker settings. If all three
match what is stored, the document is skipped without being parsed. If any differs, the document row is
updated and its chunks are replaced in one transaction, so a reader sees the old chunks or the new ones,
never both, and a second run never adds a copy. Documents that left the manifest are removed with their chunks.

The metadata is part of the fingerprint on purpose: moving a document from ``support_agent`` to ``internal``
in the manifest may leave the file unchanged, and its chunks must still get the new access rank.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Collection
from datetime import UTC, datetime
from pathlib import Path

from ..corpus import Corpus, Document, load_corpus
from ..validate import validate_corpus
from .chunk import ChunkSettings, chunk_pages
from .parse import extract_pages
from .store import DocumentRecord, IngestReport, Store


class IngestError(ValueError):
    """Ingestion refused to start: the corpus is invalid or a tenant is unknown."""


def file_checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fingerprint(doc: Document, checksum: str, chunker: str) -> str:
    payload = {"checksum": checksum, "chunker": chunker, "document": dataclasses.asdict(doc)}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def _load(root: Path, sources: Path | None, check_shape: bool) -> Corpus:
    problems = validate_corpus(root, sources, check_shape=check_shape)
    if problems:
        listed = "\n".join(f"  {problem}" for problem in problems[:10])
        raise IngestError(f"the corpus has {len(problems)} problem(s), run make corpus-validate:\n{listed}")
    return load_corpus(root)


def _select(corpus: Corpus, tenants: Collection[str] | None) -> tuple[str, ...]:
    if tenants is None:
        return tuple(corpus.tenants)
    unknown = sorted(set(tenants) - set(corpus.tenants))
    if unknown:
        raise IngestError(f"unknown tenant(s): {', '.join(unknown)}")
    return tuple(slug for slug in corpus.tenants if slug in tenants)


def ingest_corpus(
    root: Path,
    store: Store,
    *,
    tenants: Collection[str] | None = None,
    sources: Path | None = None,
    settings: ChunkSettings | None = None,
    check_shape: bool = True,
    allow_removal: bool = True,
) -> IngestReport:
    settings = settings or ChunkSettings()
    corpus = _load(root, sources, check_shape)
    report = IngestReport(started_at=datetime.now(UTC), tenants=_select(corpus, tenants), chunker=settings.name)
    for slug in report.tenants:
        store.ensure_tenant(slug, corpus.tenants[slug].name)
        stored = store.fingerprints(slug)
        documents = [doc for doc in corpus.documents if doc.tenant == slug]
        gone = sorted(set(stored) - {doc.id for doc in documents})
        if gone and not allow_removal:
            raise IngestError("document removal requires an operator")
        for doc in documents:
            report.documents_seen += 1
            checksum = file_checksum(corpus.path(doc))
            current = fingerprint(doc, checksum, settings.name)
            if stored.get(doc.id) == current:
                report.unchanged += 1
                continue
            pages = extract_pages(corpus, doc)
            record = DocumentRecord(
                tenant_id=doc.tenant,
                doc_id=doc.id,
                title=doc.title,
                access_level=doc.access_level,
                format=doc.format,
                language=doc.language,
                doc_type=doc.doc_type,
                version=doc.version,
                effective_date=doc.effective_date,
                status=doc.status,
                superseded_by=doc.superseded_by,
                valid_until=doc.valid_until,
                canary=doc.canary,
                source_path=doc.relative_path.as_posix(),
                checksum=checksum,
                fingerprint=current,
                chunker=settings.name,
                page_count=len(pages),
            )
            report.count(store.put_document(record, chunk_pages(doc.id, doc.format, pages, settings)))
        if gone:
            removed, chunks = store.remove_documents(slug, gone)
            report.removed += removed
            report.chunks_deleted += chunks
    store.record_run(report)
    return report


def pending_changes(
    root: Path,
    store: Store,
    *,
    tenants: Collection[str] | None = None,
    settings: ChunkSettings | None = None,
) -> list[str]:
    """What ingest would do, without writing anything: an empty list means the store is in sync."""
    settings = settings or ChunkSettings()
    corpus = load_corpus(root)
    changes = []
    for slug in _select(corpus, tenants):
        stored = store.fingerprints(slug)
        documents = [doc for doc in corpus.documents if doc.tenant == slug]
        for doc in documents:
            current = fingerprint(doc, file_checksum(corpus.path(doc)), settings.name)
            if doc.id not in stored:
                changes.append(f"add {slug}/{doc.id}")
            elif stored[doc.id] != current:
                changes.append(f"change {slug}/{doc.id}")
        changes.extend(f"remove {slug}/{doc_id}" for doc_id in sorted(set(stored) - {doc.id for doc in documents}))
    return changes
