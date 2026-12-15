"""Embedding providers behind one small interface: Ollama (local) and OpenAI (hosted).

Every response is checked before it is used: one vector per input, the profile's number of dimensions, finite
values. Transient failures (timeouts, 429, 5xx) are retried a few times with backoff. Error messages never
contain the API key.
"""

from __future__ import annotations

import math
import os
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from .profiles import EmbeddingProfile

OLLAMA_URL_ENV = "KC_OLLAMA_URL"
OLLAMA_DEFAULT_URL = "http://localhost:11434"
OPENAI_KEY_ENV = "OPENAI_API_KEY"
OPENAI_URL = "https://api.openai.com/v1"
RETRY_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504})
SECRET = re.compile(r"sk-[A-Za-z0-9_*\-]+")


class EmbeddingError(RuntimeError):
    """The provider could not be reached, refused the request, or returned something unusable."""


@dataclass(frozen=True)
class EmbedResult:
    vectors: list[list[float]]
    tokens: int = 0


class Embedder(Protocol):
    profile: EmbeddingProfile

    def model_version(self) -> str:
        """Identifies the exact model, so vectors from different versions never share an index."""
        ...

    def embed(self, texts: Sequence[str]) -> EmbedResult: ...


def check_vectors(vectors: Any, expected: int, profile: EmbeddingProfile) -> list[list[float]]:
    if not isinstance(vectors, list) or len(vectors) != expected:
        count = len(vectors) if isinstance(vectors, list) else "no"
        raise EmbeddingError(f"{profile.name}: asked for {expected} embeddings, got {count}")
    for vector in vectors:
        if not isinstance(vector, list) or len(vector) != profile.dimensions:
            size = len(vector) if isinstance(vector, list) else "no"
            raise EmbeddingError(f"{profile.name}: expected {profile.dimensions} dimensions, got {size}")
        if not all(isinstance(value, int | float) and math.isfinite(value) for value in vector):
            raise EmbeddingError(f"{profile.name}: an embedding contains a value that is not a finite number")
    return vectors


def _scrub(text: str) -> str:
    return SECRET.sub("sk-***", text)[:300]


class _HttpEmbedder:
    provider = "provider"

    def __init__(
        self,
        profile: EmbeddingProfile,
        base_url: str,
        client: httpx.Client | None,
        timeout: float,
        attempts: int,
        sleep: Callable[[float], None],
    ) -> None:
        self.profile = profile
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.Client(timeout=timeout)
        self.attempts = attempts
        self.sleep = sleep

    def _unreachable(self, exc: httpx.TransportError) -> EmbeddingError:
        return EmbeddingError(f"cannot reach {self.provider} at {self.base_url} ({exc.__class__.__name__})")

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        for attempt in range(1, self.attempts + 1):
            try:
                response = self.client.request(method, f"{self.base_url}{path}", **kwargs)
            except httpx.TransportError as exc:
                if attempt == self.attempts:
                    raise self._unreachable(exc) from None
            else:
                if response.status_code not in RETRY_STATUS or attempt == self.attempts:
                    return response
            self.sleep(0.5 * 2 ** (attempt - 1))
        raise AssertionError("unreachable")


class OllamaEmbedder(_HttpEmbedder):
    """A model served by Ollama on this machine: ``ollama pull bge-m3`` once, then it runs offline."""

    provider = "Ollama"

    def __init__(
        self,
        profile: EmbeddingProfile,
        base_url: str = OLLAMA_DEFAULT_URL,
        *,
        client: httpx.Client | None = None,
        timeout: float = 120,
        attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        super().__init__(profile, base_url, client, timeout, attempts, sleep)

    def _unreachable(self, exc: httpx.TransportError) -> EmbeddingError:
        return EmbeddingError(
            f"cannot reach Ollama at {self.base_url} ({exc.__class__.__name__}); is the Ollama app running?"
        )

    def model_version(self) -> str:
        response = self._request("GET", "/api/tags")
        if response.status_code != 200:
            raise EmbeddingError(f"Ollama answered {response.status_code} to /api/tags: {_scrub(response.text)}")
        names = {self.profile.model, f"{self.profile.model}:latest"}
        for model in response.json().get("models", []):
            if model.get("name") in names or model.get("model") in names:
                return str(model["digest"])
        raise EmbeddingError(f"Ollama does not have {self.profile.model}; run: ollama pull {self.profile.model}")

    def embed(self, texts: Sequence[str]) -> EmbedResult:
        # truncate=False: an input longer than the model's context is an error, not a silently shortened vector.
        body = {"model": self.profile.model, "input": list(texts), "truncate": False}
        response = self._request("POST", "/api/embed", json=body)
        if response.status_code != 200:
            raise EmbeddingError(f"Ollama answered {response.status_code}: {_scrub(response.text)}")
        data = response.json()
        vectors = check_vectors(data.get("embeddings"), len(texts), self.profile)
        return EmbedResult(vectors, int(data.get("prompt_eval_count") or 0))


class OpenAIEmbedder(_HttpEmbedder):
    provider = "OpenAI"

    def __init__(
        self,
        profile: EmbeddingProfile,
        api_key: str,
        base_url: str = OPENAI_URL,
        *,
        client: httpx.Client | None = None,
        timeout: float = 60,
        attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_key:
            raise EmbeddingError(f"{OPENAI_KEY_ENV} is not set: read -s {OPENAI_KEY_ENV} && export {OPENAI_KEY_ENV}")
        super().__init__(profile, base_url, client, timeout, attempts, sleep)
        self._headers = {"Authorization": f"Bearer {api_key}"}

    def model_version(self) -> str:
        return self.profile.model  # OpenAI pins a model by its name; there is no digest to read

    def embed(self, texts: Sequence[str]) -> EmbedResult:
        body = {"model": self.profile.model, "input": list(texts), "encoding_format": "float"}
        response = self._request("POST", "/embeddings", json=body, headers=self._headers)
        if response.status_code in (401, 403):
            raise EmbeddingError(f"OpenAI refused the API key ({response.status_code})")
        if response.status_code != 200:
            raise EmbeddingError(f"OpenAI answered {response.status_code}: {_scrub(response.text)}")
        data = response.json()
        items = sorted(data.get("data", []), key=lambda item: item["index"])
        vectors = check_vectors([item.get("embedding") for item in items], len(texts), self.profile)
        return EmbedResult(vectors, int(data.get("usage", {}).get("total_tokens") or 0))


def make_embedder(profile: EmbeddingProfile, env: Mapping[str, str] = os.environ) -> Embedder:
    if profile.provider == "ollama":
        return OllamaEmbedder(profile, env.get(OLLAMA_URL_ENV) or OLLAMA_DEFAULT_URL)
    if profile.provider == "openai":
        return OpenAIEmbedder(profile, env.get(OPENAI_KEY_ENV, ""))
    raise EmbeddingError(f"no client for provider {profile.provider!r}")
