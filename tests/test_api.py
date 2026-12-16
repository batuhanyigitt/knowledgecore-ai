"""HTTP contract, authenticated scope and isolated PostgreSQL integration."""

import json
import secrets
import time
from unittest.mock import Mock

import jwt
import psycopg
import pytest
from fakes import HashEmbedder
from fastapi.testclient import TestClient

from knowledgecore import api
from knowledgecore.answers import Answer, AnswerError, Claim
from knowledgecore.embed import PROFILES, EmbeddingStore, embed_chunks

QUESTION = {"question": "Can I use BLIK?", "language": "en"}
SAMPLE = Answer("answered", "en", "Yes.", (Claim("Yes.", ("oakline-faq#p1-c1",)),))


def auth(secret: str, role: str = "customer", tenant: str = "oakline") -> dict[str, str]:
    now = int(time.time())
    claims = dict(
        sub="test", iss="knowledgecore", aud="knowledgecore-api", tenant=tenant, role=role, iat=now, exp=now + 120
    )
    return {"Authorization": "Bearer " + jwt.encode(claims, secret, algorithm="HS256")}


@pytest.fixture
def secret(monkeypatch: pytest.MonkeyPatch) -> str:
    value = secrets.token_hex(32)
    monkeypatch.setenv("KC_JWT_SECRET", value)
    api.cached_answer.cache_clear()
    return value


@pytest.fixture
def client():
    with TestClient(api.app) as http:
        yield http
    api.cached_answer.cache_clear()


def test_auth_and_scope_cannot_be_overridden(client, secret, monkeypatch):
    action = Mock()
    monkeypatch.setattr(api, "answer", action)
    assert client.post("/ask", json=QUESTION).status_code == 401
    assert client.post("/ask", headers=auth(secrets.token_hex(32)), json=QUESTION).status_code == 401
    for extra in (
        {"tenant": "lale"},
        {"role": "staff"},
        {"question": " "},
        {"language": "xx"},
        {"question": "a" * 2001},
    ):
        response = client.post("/ask", headers=auth(secret), json=QUESTION | extra)
        assert response.status_code == 422 and response.json()["code"] == "invalid_request"
    action.assert_not_called()


def test_staff_only_ingest(client, secret, monkeypatch):
    ingest = Mock(return_value={"unchanged": 16})
    monkeypatch.setattr(api, "ingest", ingest)
    for role in ("customer", "support_agent"):
        assert client.post("/ingest", headers=auth(secret, role), json={}).status_code == 403
    assert client.post("/ingest", headers=auth(secret, "staff"), json={"path": "/tmp"}).status_code == 422
    assert client.post("/ingest", headers=auth(secret, "staff"), json={}).json() == {"unchanged": 16}
    ingest.assert_called_once_with(api.Principal("oakline", api.Role.STAFF))


def test_json_and_sse(client, secret, monkeypatch):
    monkeypatch.setattr(api, "answer", Mock(return_value=SAMPLE))
    headers = auth(secret)
    response = client.post("/ask", headers=headers, json=QUESTION)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    sse = client.post("/ask", headers=headers | {"Accept": "text/event-stream"}, json=QUESTION)
    assert sse.headers["content-type"].startswith("text/event-stream")
    parts = sse.text.strip().split("\n\n")
    assert [part.splitlines()[0] for part in parts] == ["event: status", "event: claim", "event: done"]
    assert json.loads(parts[-1].split("data: ")[1]) == response.json()


def test_errors_are_redacted_before_and_after_stream_start(client, secret, monkeypatch):
    monkeypatch.setattr(api, "answer", Mock(side_effect=AnswerError("private detail")))
    response = client.post("/ask", headers=auth(secret), json=QUESTION)
    assert response.status_code == 503 and response.json()["retryable"]
    sse = client.post("/ask", headers=auth(secret), json=QUESTION | {"stream": True})
    assert "event: error" in sse.text and "event: done" not in sse.text
    assert "private detail" not in response.text + sse.text


def test_cache_is_bound_to_principal_and_current_sources(secret, monkeypatch):
    model = Mock(return_value=SAMPLE)
    monkeypatch.setattr(api, "generate", model)
    for tenant, role, text in [
        ("oakline", "customer", "a"),
        ("oakline", "customer", "a"),
        ("oakline", "staff", "a"),
        ("lale", "staff", "a"),
        ("lale", "staff", "b"),
    ]:
        api.cached_answer(api.Principal(tenant, api.Role(role)), "Question?", "en", (("id", text),))
    assert model.call_count == 4


@pytest.mark.db
def test_http_ingest_then_restricted_search(client, secret, monkeypatch, pg_conninfo):
    monkeypatch.setenv("KC_DATABASE_URL", pg_conninfo)
    monkeypatch.setenv("KC_READER_DATABASE_URL", pg_conninfo)
    for added in (16, 0):
        response = client.post("/ingest", headers=auth(secret, "staff"), json={})
        assert response.status_code == 200 and response.json()["added"] == added
        assert response.json()["embedding_required"]
    embedder = HashEmbedder(PROFILES["bge-m3"])
    with psycopg.connect(pg_conninfo, autocommit=True) as conn:
        assert conn.execute("SELECT DISTINCT tenant_id FROM chunks").fetchall() == [("oakline",)]
        embed_chunks(EmbeddingStore(conn), embedder)
        assert client.post("/ask", headers=auth(secret), json=QUESTION).status_code == 503

    connect = psycopg.connect

    def restricted(*args, **kwargs):
        conn = connect(*args, **kwargs)
        conn.execute("SET SESSION AUTHORIZATION kc_reader")
        return conn

    monkeypatch.setattr(api, "psycopg", Mock(connect=restricted))
    monkeypatch.setattr("knowledgecore.retrieval.make_embedder", lambda _: embedder)
    reranker = Mock()
    reranker.ranked_scores.side_effect = lambda question, texts: dict.fromkeys(texts, 1.0)
    monkeypatch.setattr(api, "encoder", lambda: reranker)

    def generate(http, language, question, sources):
        assert sources and all(key.startswith("oakline-") for key in sources)
        return Answer("answered", language, "Test.", (Claim("Test.", (next(iter(sources)),)),))

    monkeypatch.setattr(api, "generate", generate)
    response = client.post("/ask", headers=auth(secret), json=QUESTION)
    assert response.status_code == 200 and response.json()["claims"]
    assert client.post("/ask", headers=auth(secret, tenant="lale"), json=QUESTION).status_code == 503


def test_sse_sources_are_opt_in_and_cited_only(client, secret, monkeypatch):
    from contextlib import nullcontext

    monkeypatch.setenv("KC_READER_DATABASE_URL", "dbname=sample")
    monkeypatch.setattr(api, "psycopg", Mock(connect=Mock(return_value=nullcontext(Mock()))))
    monkeypatch.setattr(api, "require_reader_login", Mock())
    monkeypatch.setattr(api, "encoder", Mock())
    model = Mock()
    model.embed.return_value.vectors = [[0.1]]
    monkeypatch.setattr(api, "verified_embedder", Mock(return_value=model))
    cited = SAMPLE.claims[0].chunk_ids[0]
    monkeypatch.setattr(api, "select_sources", Mock(return_value={cited: "BLIK", "other": "unused"}))
    monkeypatch.setattr(api, "cached_answer", Mock(return_value=SAMPLE))
    headers = auth(secret)
    assert "sources" not in client.post("/ask", headers=headers, json=QUESTION).json()
    response = client.post("/ask", headers=headers, json=QUESTION | {"stream": True, "include_sources": True})
    done = json.loads(response.text.split("event: done\ndata: ")[1])
    assert done["sources"] == {cited: "BLIK"}


def test_trace_cache_scope_errors_and_privacy(client, secret, monkeypatch):
    from contextlib import nullcontext

    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from knowledgecore import telemetry

    exporter = InMemorySpanExporter()
    provider = telemetry.TracerProvider()
    provider.add_span_processor(telemetry.SimpleSpanProcessor(exporter))
    monkeypatch.setattr(telemetry, "tracer", provider.get_tracer("test"))
    monkeypatch.setenv("KC_READER_DATABASE_URL", "dbname=sample")
    monkeypatch.setattr(api, "psycopg", Mock(connect=Mock(return_value=nullcontext(Mock()))))
    monkeypatch.setattr(api, "require_reader_login", Mock())
    monkeypatch.setattr(api, "encoder", Mock())
    model = Mock()
    model.embed.return_value.vectors = [[0.1]]
    monkeypatch.setattr(api, "verified_embedder", Mock(return_value=model))
    monkeypatch.setattr(api, "select_sources", Mock(return_value={"id": "private passage"}))
    monkeypatch.setattr(api, "generate", Mock(return_value=SAMPLE))
    headers = auth(secret)
    first = client.post("/ask", headers=headers, json=QUESTION)
    second = client.post("/ask", headers=headers, json=QUESTION | {"stream": True})
    model.embed.side_effect = AnswerError("private failure")
    failure = client.post("/ask", headers=headers, json=QUESTION | {"stream": True})
    assert "event: error" in failure.text
    raw = "".join(telemetry.record(span) for span in exporter.get_finished_spans())
    for private in (QUESTION["question"], headers["Authorization"], "private passage", "private failure", secret):
        assert private not in raw
    rows = [json.loads(line) for line in raw.splitlines()]
    roots = [r for r in rows if r["name"] == "ask"]
    assert [r["request_id"] for r in roots] == [r.headers["x-request-id"] for r in (first, second, failure)]
    assert [r.get("cache") for r in roots] == ["miss", "hit", None]
    assert roots[-1]["failed"] and roots[-1]["http_status"] == 200
    assert [r["parent"] for r in rows if r["name"] == "generate"] == [roots[0]["span_id"]]
    assert [r["n"] for r in telemetry.summary(rows)] == [1, 1]


def test_latency_nearest_rank_excludes_errors():
    from knowledgecore.telemetry import summary

    rows = [dict(name="ask", cache="hit", failed=i > 20, ms=i, api_usd=0.0) for i in range(1, 22)]
    assert list(summary(rows)) == [dict(cache="hit", n=20, p50_ms=10, p95_ms=19, api_usd_per_response=0)]


def test_public_demo_scope(client, secret, monkeypatch):
    action = Mock(return_value=SAMPLE)
    monkeypatch.setattr(api, "answer", action)
    monkeypatch.delenv("KC_LOCAL_DEMO", raising=False)
    for headers in (auth(secret, "staff"), auth(secret, "support_agent"), auth(secret, tenant="lale")):
        assert client.post("/demo/ask", headers=headers, json=QUESTION).status_code == 403
    action.assert_not_called()
    assert client.post("/demo/ask", headers=auth(secret), json=QUESTION).status_code == 200
    monkeypatch.setenv("KC_LOCAL_DEMO", "1")
    assert client.post("/demo/ask", headers=auth(secret), json=QUESTION).status_code == 403
    action.assert_called_once()
