"""Embeddings: profiles, provider clients, and the pipeline that fills the vector columns of chunks."""

from .clients import Embedder, EmbeddingError, EmbedResult, OllamaEmbedder, OpenAIEmbedder, make_embedder
from .pipeline import EmbedReport, ProfileStatus, embed_chunks, embedding_status
from .profiles import DEFAULT_PROFILE, INPUT_FORMAT, PROFILES, EmbeddingProfile, embedding_input, get_profile
from .store import EmbeddingStore

__all__ = [
    "DEFAULT_PROFILE",
    "INPUT_FORMAT",
    "PROFILES",
    "EmbedReport",
    "EmbedResult",
    "Embedder",
    "EmbeddingError",
    "EmbeddingProfile",
    "EmbeddingStore",
    "OllamaEmbedder",
    "OpenAIEmbedder",
    "ProfileStatus",
    "embed_chunks",
    "embedding_input",
    "embedding_status",
    "get_profile",
    "make_embedder",
]
