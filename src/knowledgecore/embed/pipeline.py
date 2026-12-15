"""Fill the embedding column of a profile: only chunks without a vector, in batches.

Ingest replaces the chunks of a changed document, and the new rows have no vector, so a second run embeds only
what changed. If the stored model version, dimensions or input format differ from the current ones, every
vector of the profile is cleared first: vectors from two models in one index would be compared as if they
were alike. One run per profile at a time, guarded by an advisory lock.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from .clients import Embedder, EmbeddingError, check_vectors
from .profiles import INPUT_FORMAT, PROFILES, EmbeddingProfile, embedding_input
from .store import EmbeddingStore


@dataclass
class EmbedReport:
    profile: EmbeddingProfile
    version: str
    cleared: int = 0
    embedded: int = 0
    batches: int = 0
    tokens: int = 0
    seconds: float = 0.0
    with_vector: int = 0
    total: int = 0

    @property
    def cost_usd(self) -> float:
        return self.tokens * self.profile.usd_per_million_tokens / 1_000_000

    def summary(self) -> str:
        line = (
            f"{self.profile.name}: {self.embedded} embedded in {self.batches} batch(es), {self.seconds:.1f} s, "
            f"{self.cleared} cleared; {self.with_vector}/{self.total} chunks have a {self.profile.dimensions}-d vector"
        )
        if self.profile.usd_per_million_tokens:
            line += f"; {self.tokens} tokens, {self.cost_usd:.6f} USD"
        return line


def embed_chunks(
    store: EmbeddingStore,
    embedder: Embedder,
    *,
    limit: int | None = None,
    batch_size: int | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> EmbedReport:
    profile = embedder.profile
    if not store.try_lock(profile):
        raise EmbeddingError(f"another embed run for {profile.name} is in progress")
    try:
        report = EmbedReport(profile, embedder.model_version())
        stored = store.stored_model(profile)
        current = (profile.model, profile.dimensions, report.version, INPUT_FORMAT)
        if stored is not None and (stored.model, stored.dimensions, stored.version, stored.input_format) != current:
            report.cleared = store.clear(profile)
        store.save_model(profile, report.version, INPUT_FORMAT)

        size = batch_size or profile.batch_size
        started = clock()
        while limit is None or report.embedded < limit:
            batch = store.pending(profile, size if limit is None else min(size, limit - report.embedded))
            if not batch:
                break
            result = embedder.embed([embedding_input(chunk.title, chunk.heading, chunk.text) for chunk in batch])
            vectors = check_vectors(result.vectors, len(batch), profile)
            store.save_vectors(profile, [(chunk.id, vector) for chunk, vector in zip(batch, vectors, strict=True)])
            report.embedded += len(batch)
            report.batches += 1
            report.tokens += result.tokens
        report.seconds = clock() - started
        report.with_vector, report.total = store.coverage(profile)
        return report
    finally:
        store.unlock(profile)


@dataclass(frozen=True)
class ProfileStatus:
    profile: EmbeddingProfile
    version: str | None
    with_vector: int
    total: int
    stored_dimensions: list[int]
    hnsw_index: bool


def embedding_status(store: EmbeddingStore) -> list[ProfileStatus]:
    out = []
    for profile in PROFILES.values():
        stored = store.stored_model(profile)
        with_vector, total = store.coverage(profile)
        out.append(
            ProfileStatus(
                profile=profile,
                version=stored.version if stored else None,
                with_vector=with_vector,
                total=total,
                stored_dimensions=store.stored_dimensions(profile),
                hnsw_index=store.has_hnsw_index(profile),
            )
        )
    return out
