"""Embedding profiles: which model fills which column, and what text it sees.

A profile ties a model to a column of ``chunks`` (see ``migrations/0002_embeddings.sql``). Development uses the
local model, so indexing costs nothing and works offline; the hosted model is there to compare against it.
"""

from __future__ import annotations

from dataclasses import dataclass

# How a chunk becomes embedding input. Changing it changes every vector, so it is stored per profile and a
# different value makes the next run embed everything again.
INPUT_FORMAT = "title+heading+text/v1"


@dataclass(frozen=True)
class EmbeddingProfile:
    name: str
    provider: str
    model: str
    dimensions: int
    column: str
    batch_size: int
    usd_per_million_tokens: float = 0.0


PROFILES: dict[str, EmbeddingProfile] = {
    profile.name: profile
    for profile in (
        # BAAI bge-m3 through Ollama: multilingual, 1024 dimensions, runs on the Mac.
        EmbeddingProfile("bge-m3", "ollama", "bge-m3", 1024, "embedding_bge_m3", batch_size=32),
        # OpenAI text-embedding-3-small: 1536 dimensions, 0.02 USD per million tokens (checked 2026-12-15).
        EmbeddingProfile(
            "openai-3-small",
            "openai",
            "text-embedding-3-small",
            1536,
            "embedding_openai_3_small",
            batch_size=128,
            usd_per_million_tokens=0.02,
        ),
    )
}
DEFAULT_PROFILE = "bge-m3"


def get_profile(name: str) -> EmbeddingProfile:
    try:
        return PROFILES[name]
    except KeyError:
        raise ValueError(f"unknown embedding profile {name!r}; choose from {', '.join(PROFILES)}") from None


def embedding_input(title: str, heading: str, text: str) -> str:
    """The document title and section path give a chunk its context; a bare table row has none."""
    context = "\n".join(part for part in (title, heading) if part)
    return f"{context}\n\n{text}" if context else text
