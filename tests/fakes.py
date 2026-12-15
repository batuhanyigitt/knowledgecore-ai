"""Test doubles that need no model and no network."""

from __future__ import annotations

import hashlib
import math
import random
from collections.abc import Sequence

from knowledgecore.embed import EmbeddingProfile, EmbedResult


class HashEmbedder:
    """Deterministic unit vectors from a hash of the text: the same text always gets the same vector."""

    def __init__(self, profile: EmbeddingProfile, version: str = "hash-1", dimensions: int | None = None) -> None:
        self.profile = profile
        self.version = version
        self.dimensions = dimensions or profile.dimensions
        self.calls: list[list[str]] = []

    def model_version(self) -> str:
        return self.version

    def vector(self, text: str) -> list[float]:
        seed = int.from_bytes(hashlib.sha256(f"{self.version}:{text}".encode()).digest()[:8], "big")
        rng = random.Random(seed)
        values = [rng.uniform(-1, 1) for _ in range(self.dimensions)]
        norm = math.sqrt(sum(value * value for value in values))
        return [value / norm for value in values]

    def embed(self, texts: Sequence[str]) -> EmbedResult:
        self.calls.append(list(texts))
        return EmbedResult([self.vector(text) for text in texts], tokens=sum(len(text.split()) for text in texts))
