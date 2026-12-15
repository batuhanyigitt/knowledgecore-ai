"""Ingestion: corpus files, clean page text, chunks, and the documents and chunks tables."""

from .chunk import Chunk, ChunkSettings, chunk_pages
from .parse import Page, ParseError, extract_pages
from .pipeline import IngestError, ingest_corpus, pending_changes
from .store import DocumentRecord, IngestReport, MemoryStore, Outcome, Store, StoredChunk, TenantStats, WriteResult

__all__ = [
    "Chunk",
    "ChunkSettings",
    "DocumentRecord",
    "IngestError",
    "IngestReport",
    "MemoryStore",
    "Outcome",
    "Page",
    "ParseError",
    "Store",
    "StoredChunk",
    "TenantStats",
    "WriteResult",
    "chunk_pages",
    "extract_pages",
    "ingest_corpus",
    "pending_changes",
]
