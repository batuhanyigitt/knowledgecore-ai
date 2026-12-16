"""HTTP v1. JWT establishes scope. SSE publishes verified claims only."""

import json
import logging
import os
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Annotated
from uuid import uuid4

import httpx
import psycopg
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from opentelemetry import trace
from psycopg.conninfo import make_conninfo
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .access import AccessError, Principal, authenticate, require_reader_login
from .answers import Answer, generate, select_sources
from .corpus import LANGUAGES, Role
from .embed.clients import OLLAMA_DEFAULT_URL
from .ingest import IngestError, ParseError, ingest_corpus
from .ingest.postgres import PostgresStore
from .rerank import CrossEncoder
from .retrieval import verified_embedder
from .telemetry import AskTrace, stage

app = FastAPI(title="KnowledgeCore", version="1.0.0")
app.add_middleware(AskTrace)
log = logging.getLogger(__name__)
bearer = HTTPBearer(auto_error=False)


class AskBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=2000)
    language: str
    stream: bool = False
    include_sources: bool = False

    @field_validator("language")
    @classmethod
    def supported(cls, value: str) -> str:
        if value not in LANGUAGES:
            raise ValueError("unsupported language")
        return value


class IngestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Failure(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        self.status = status
        self.detail = {"code": code, "message": message, "retryable": status == 503}


@app.exception_handler(Failure)
async def failed(request: Request, exc: Failure) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else {}
    return JSONResponse(exc.detail, status_code=exc.status, headers=headers)


@app.exception_handler(RequestValidationError)
async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
    return await failed(request, Failure(422, "invalid_request", "Check request fields."))


def principal(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> Principal:
    secret = os.environ.get("KC_JWT_SECRET", "")
    if len(secret.encode()) < 32:
        raise Failure(503, "auth_unavailable", "Authentication is not configured.")
    try:
        return authenticate(credentials.credentials if credentials else "", secret)
    except AccessError:
        raise Failure(401, "unauthorized", "Valid bearer token required.") from None


Caller = Annotated[Principal, Depends(principal)]


def database(name: str) -> str:
    url = os.environ.get(name)
    if not url:
        raise Failure(503, "database_unavailable", "Database is not configured.")
    return make_conninfo(url, connect_timeout=5)


@lru_cache(maxsize=1)
def encoder() -> CrossEncoder:
    return CrossEncoder()


@lru_cache(maxsize=64)
def cached_answer(caller: Principal, question: str, language: str, sources: tuple[tuple[str, str], ...]) -> Answer:
    trace.get_current_span().set_attribute("cache", "miss")
    with stage("generate"), httpx.Client(base_url=OLLAMA_DEFAULT_URL, timeout=90, trust_env=False) as http:
        return generate(http, language, question, dict(sources))


@dataclass(frozen=True)
class SourcedAnswer(Answer):
    sources: dict[str, str] = field(default_factory=dict)


def answer(caller: Principal, body: AskBody) -> Answer:
    with psycopg.connect(database("KC_READER_DATABASE_URL"), autocommit=True) as conn:
        conn.execute("SET statement_timeout = '5s'")
        if os.environ.get("KC_LOCAL_DEMO") == "1":
            conn.execute("SET SESSION AUTHORIZATION kc_reader")
        require_reader_login(conn)
        with stage("embed"):
            embedder = verified_embedder(conn, caller)
            vector = embedder.embed([body.question]).vectors[0]
        with stage("retrieve_rerank"):
            sources = select_sources(conn, encoder(), caller.tenant, caller.role, body.question, vector)
    root = trace.get_current_span()
    root.set_attribute("cache", "hit")
    result = cached_answer(caller, body.question, body.language, tuple(sources.items()))
    root.set_attribute("api_usd", 0.0)  # Local Ollama, excludes hardware and power.
    root.set_attribute("outcome", result.status)
    if body.include_sources:
        cited = {key: sources[key] for claim in result.claims for key in claim.chunk_ids}
        return SourcedAnswer(result.status, result.language, result.answer, result.claims, cited)
    return result


def ingest(caller: Principal) -> dict[str, int | bool]:
    with PostgresStore(database("KC_DATABASE_URL")) as store, store.conn.transaction():
        store.conn.execute("SET LOCAL statement_timeout = '30s'")
        store.conn.execute("SET LOCAL lock_timeout = '5s'")
        report = ingest_corpus(
            Path("corpus"), store, sources=Path("corpus_src/pdf"), tenants=[caller.tenant], allow_removal=False
        )
        pending = store.conn.execute(
            "SELECT EXISTS(SELECT FROM chunks WHERE tenant_id = %s AND embedding_bge_m3 IS NULL)",
            (caller.tenant,),
        ).fetchone()
    return dict(
        added=report.added,
        changed=report.changed,
        unchanged=report.unchanged,
        chunks_written=report.chunks_written,
        embedding_required=bool(pending and pending[0]),
    )


def failure(exc: Exception, request_id: str) -> Failure:
    if isinstance(exc, Failure):
        return exc
    log.warning("request_id=%s error_type=%s", request_id, type(exc).__name__)
    if isinstance(exc, (IngestError, ParseError)):
        return Failure(409, "corpus_conflict", "Check the server corpus before retrying.")
    return Failure(503, "service_unavailable", "Request could not be completed.")


def event(name: str, value: object) -> str:
    return f"event: {name}\ndata: {json.dumps(value, ensure_ascii=False)}\n\n"


def stream(caller: Principal, body: AskBody, request_id: str) -> Iterator[str]:
    yield event("status", {"state": "processing", "request_id": request_id})
    try:
        result = answer(caller, body)
    except Exception as exc:
        trace.get_current_span().set_status(trace.StatusCode.ERROR)
        yield event("error", failure(exc, request_id).detail)
        return
    for claim in result.claims:
        yield event("claim", asdict(claim))
    yield event("done", asdict(result))


@app.post("/ask", response_model=None)
def ask_route(body: AskBody, caller: Caller, request: Request) -> JSONResponse | StreamingResponse:
    request_id = request.state.request_id
    headers = {"Cache-Control": "no-store", "X-Request-ID": request_id}
    if body.stream or "text/event-stream" in request.headers.get("accept", ""):
        headers["X-Accel-Buffering"] = "no"
        return StreamingResponse(stream(caller, body, request_id), media_type="text/event-stream", headers=headers)
    try:
        return JSONResponse(asdict(answer(caller, body)), headers=headers)
    except Exception as exc:
        raise failure(exc, request_id) from None


@app.post("/demo/ask", response_model=None, include_in_schema=False)
def demo_ask(body: AskBody, caller: Caller, request: Request) -> JSONResponse | StreamingResponse:
    if caller.tenant != "oakline" or caller.role != Role.CUSTOMER or os.getenv("KC_LOCAL_DEMO") == "1":
        raise Failure(403, "forbidden", "Public demo requires the Oakline customer account.")
    return ask_route(body, caller, request)


@app.post("/ingest")
def ingest_route(body: IngestBody, caller: Caller) -> JSONResponse:
    if caller.role != Role.STAFF:
        raise Failure(403, "forbidden", "Staff access required.")
    request_id = uuid4().hex
    try:
        return JSONResponse(ingest(caller), headers={"X-Request-ID": request_id})
    except Exception as exc:
        raise failure(exc, request_id) from None
