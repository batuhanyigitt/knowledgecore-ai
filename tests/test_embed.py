"""Embedding profiles and provider clients, against fake HTTP servers: no model, no network, no key."""

import json
import re

import httpx
import pytest
from conftest import REPO

from knowledgecore.embed import (
    PROFILES,
    EmbeddingError,
    OllamaEmbedder,
    OpenAIEmbedder,
    embedding_input,
    get_profile,
    make_embedder,
)

BGE = PROFILES["bge-m3"]
OPENAI = PROFILES["openai-3-small"]


def vectors(count: int, dims: int) -> list[list[float]]:
    return [[0.1] * dims for _ in range(count)]


def test_every_profile_has_a_typed_column_and_an_hnsw_index_in_the_migration() -> None:
    migration = (REPO / "migrations" / "0002_embeddings.sql").read_text(encoding="utf-8")
    columns = dict(re.findall(r"ADD COLUMN (\w+) vector\((\d+)\)", migration))
    assert {profile.column: str(profile.dimensions) for profile in PROFILES.values()} == columns
    for profile in PROFILES.values():
        assert f"USING hnsw ({profile.column} vector_cosine_ops)" in migration


def test_the_embedding_input_gives_a_chunk_its_document_and_section() -> None:
    assert embedding_input("Returns and refunds", "How long you have", "30 days.") == (
        "Returns and refunds\nHow long you have\n\n30 days."
    )
    assert embedding_input("Kettle manual", "", "Descaling") == "Kettle manual\n\nDescaling"


def test_an_unknown_profile_is_an_error() -> None:
    with pytest.raises(ValueError, match="choose from bge-m3, openai-3-small"):
        get_profile("ada")


def ollama(handler: httpx.MockTransport) -> OllamaEmbedder:
    return OllamaEmbedder(BGE, client=httpx.Client(transport=handler), sleep=lambda _: None)


def test_ollama_sends_a_batch_without_truncation_and_returns_its_vectors() -> None:
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"embeddings": vectors(2, 1024), "prompt_eval_count": 7})

    result = ollama(httpx.MockTransport(handler)).embed(["a", "b"])
    assert seen == [{"model": "bge-m3", "input": ["a", "b"], "truncate": False}]
    assert len(result.vectors) == 2 and result.tokens == 7


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (json.dumps({"embeddings": vectors(2, 768)}), "expected 1024 dimensions, got 768"),
        (json.dumps({"embeddings": vectors(1, 1024)}), "asked for 2 embeddings, got 1"),
        ('{"embeddings": [[NaN' + ", 0.1" * 1023 + "]" + ", [0.1" + ", 0.1" * 1023 + "]]}", "not a finite number"),
        ("{}", "asked for 2 embeddings, got no"),
    ],
)
def test_a_response_of_the_wrong_shape_is_refused(payload: str, message: str) -> None:
    client = ollama(httpx.MockTransport(lambda request: httpx.Response(200, content=payload.encode())))
    with pytest.raises(EmbeddingError, match=message):
        client.embed(["a", "b"])


def test_a_busy_server_is_retried() -> None:
    answers = iter([httpx.Response(503), httpx.Response(200, json={"embeddings": vectors(1, 1024)})])
    assert len(ollama(httpx.MockTransport(lambda request: next(answers))).embed(["a"]).vectors) == 1


def test_an_unreachable_ollama_says_what_to_check() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    with pytest.raises(EmbeddingError, match="is the Ollama app running"):
        ollama(httpx.MockTransport(refuse)).embed(["a"])


def test_the_ollama_model_version_is_its_digest() -> None:
    tags = {"models": [{"name": "llama3:latest", "digest": "aaa"}, {"name": "bge-m3:latest", "digest": "sha-bge"}]}
    client = ollama(httpx.MockTransport(lambda request: httpx.Response(200, json=tags)))
    assert client.model_version() == "sha-bge"


def test_a_model_that_was_never_pulled_says_how_to_pull_it() -> None:
    client = ollama(httpx.MockTransport(lambda request: httpx.Response(200, json={"models": []})))
    with pytest.raises(EmbeddingError, match="run: ollama pull bge-m3"):
        client.model_version()


KEY = "sk-test-0123456789abcdef"


def openai(handler: httpx.MockTransport) -> OpenAIEmbedder:
    return OpenAIEmbedder(OPENAI, KEY, client=httpx.Client(transport=handler), sleep=lambda _: None)


def test_openai_results_are_put_back_in_input_order_and_tokens_are_counted() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {KEY}"
        assert json.loads(request.content)["model"] == "text-embedding-3-small"
        data = [{"index": 1, "embedding": [0.2] * 1536}, {"index": 0, "embedding": [0.1] * 1536}]
        return httpx.Response(200, json={"data": data, "usage": {"total_tokens": 12}})

    result = openai(httpx.MockTransport(handler)).embed(["first", "second"])
    assert [vector[0] for vector in result.vectors] == [0.1, 0.2]
    assert result.tokens == 12


@pytest.mark.parametrize("status", [401, 400])
def test_openai_errors_never_contain_the_key(status: int) -> None:
    body = {"error": {"message": f"Incorrect API key provided: {KEY}"}}
    client = openai(httpx.MockTransport(lambda request: httpx.Response(status, json=body)))
    with pytest.raises(EmbeddingError) as raised:
        client.embed(["a"])
    assert KEY not in str(raised.value)


def test_openai_needs_a_key() -> None:
    with pytest.raises(EmbeddingError, match="read -s OPENAI_API_KEY"):
        make_embedder(OPENAI, env={})


def test_ollama_url_can_be_changed() -> None:
    embedder = make_embedder(BGE, env={"KC_OLLAMA_URL": "http://studio.local:11434/"})
    assert isinstance(embedder, OllamaEmbedder) and embedder.base_url == "http://studio.local:11434"
