# KnowledgeCore AI — Architecture

KnowledgeCore answers support questions for several online stores from their own documents: return policies,
shipping rules, product manuals, supplier specs and internal procedures. The guiding rules:
**the database decides who may read what, every claim points to a retrieved chunk, and "not enough evidence"
is a normal answer.**

This document describes the target design for v0.1. The [status table](#status) says what is built.

## Who asks

Every request runs as one **principal**: a tenant and a role. Nothing in the request body can change either.

| Role | Reads documents at | Typical caller |
|---|---|---|
| `customer` | `public` | The store's chat widget |
| `support_agent` | `public`, `support_agent` | The support team; CommerceFlow drafting a reply |
| `staff` | `public`, `support_agent`, `internal` | Operations, purchasing, product safety |

Access levels are ordered, so a role reads its own level and every level below it
(`knowledgecore.corpus.readable_levels`). A principal never reads another tenant's documents, at any level.

## Flow

```mermaid
flowchart LR
    subgraph Ingestion
        SRC[corpus/ + manifest.toml] --> PARSE[parse Markdown / PDF\npage numbers kept]
        PARSE --> CHUNK[chunk + checksum]
        CHUNK --> EMB[embed\nmodel + version recorded]
        EMB --> DB[(PostgreSQL\npgvector + full-text)]
    end
    subgraph Question
        C[chat UI / MCP client / CommerceFlow] -- token: tenant + role --> API[FastAPI /ask]
        API -- SET LOCAL app.tenant_id,\napp.clearance --> DB
        DB -- row-level security filters\nbefore ranking --> HY[hybrid retrieval\nvector + full-text, RRF]
        HY --> RR[reranker]
        RR -- chunks as data --> LLM[LLM]
        LLM -- claims + chunk ids --> V[citation validator]
        V -- cited chunk not retrieved --> X[reject]
        V -- no support --> IE[insufficient_evidence]
        V --> ANS[answer + sources, streamed]
    end
```

## Boundaries

| Module | Responsibility | Must NOT | Status |
|---|---|---|---|
| `corpus` | Load the manifest, access levels and roles, validate the corpus, build PDFs | read the database | built |
| `ingest` | Parse, chunk, checksum, upsert documents and chunks | decide access (it copies it from the manifest) | built |
| `retrieval` | Vector, full-text and hybrid search, reranking, metadata filters | filter by tenant or role in Python | vector, hybrid, metadata filters and reranking built, RLS requires 0003 |
| `answer` | Prompt, structured output, citation validator | call any tool that writes | local CLI built |
| `api` | Auth, principal from the token, `/ingest`, `/ask` (SSE) | take tenant or role from the request body | built |
| `mcp` | Read-only MCP tools `search_knowledge`, `get_document` | accept a tenant as a tool argument | built |
| `evals` | Golden set, retrieval metrics, judge, leak and injection tests | run against live models in CI | golden set, retrieval metrics, local judge and injection checks built |

## Access control in the database

Filtering by tenant in application code works until one query forgets it. KnowledgeCore enforces access with
PostgreSQL row-level security, so a forgotten filter returns nothing instead of another store's data.

[Migration 0003](../migrations/0003_access.sql) creates the cluster-wide NOLOGIN group
`kc_reader` and forces RLS on chunks and documents. The migration account needs permission to
create roles and switch to this group. Provision a separate restricted login with membership in
`kc_reader` for `KC_READER_DATABASE_URL`. Keep `KC_DATABASE_URL` for maintenance and offline evaluation.
The group reads active chunks and embedding metadata only. Ingestion uses the maintenance account.

`ask-jwt` verifies `KC_ACCESS_TOKEN` using HS256 and a random server-only `KC_JWT_SECRET` of at
least 32 bytes. Required claims are issuer `iss=knowledgecore`, audience `aud=knowledgecore-api`,
nonempty `sub`, integer `iat` and `exp` in epoch seconds, `tenant` and `role`. Never pass secrets
as CLI arguments. Only the trusted application can hold database credentials. The database trusts
the application to set the verified principal, so direct SQL access is outside this boundary.

- Each scoped read uses an idle connection and a fresh transaction. `SET LOCAL ROLE kc_reader`
  and transaction-local `set_config` calls bind `app.tenant_id` and `app.clearance_rank`.
  No model request runs inside this transaction.
- If the settings are missing, `current_setting(..., true)` returns NULL and the policy matches **no rows**:
  the failure mode is an empty result, never everything.
- The application connects as a role that does not own the tables and has no `BYPASSRLS`.
- `chunks` carries `tenant_id` and `access_rank` copied from its document, so the policy needs no join.
  A composite foreign key with `ON UPDATE CASCADE` keeps the copies equal to the document's values, and
  ingestion notices a manifest-only change of access level (see [Ingestion](#ingestion)).
- Retrieval only ever sees rows the policy lets through. One catch: with an approximate (HNSW) vector index,
  PostgreSQL applies the filter after the index scan, so a narrow principal can get fewer than k results.
  pgvector's iterative index scans (0.8 and later) keep scanning until enough rows pass; recall is measured per
  role to confirm it.

**A refusal looks like a miss.** If a customer asks about something only staff may read, the answer is
`insufficient_evidence`, exactly as for a question the documents do not cover. Saying "you are not allowed to
see this" would confirm that the document exists.

## Answers bound to evidence

The model returns structured output, never free text:

```json
{
  "status": "answered",
  "language": "tr",
  "answer": "…",
  "claims": [{"text": "…", "chunk_ids": ["oakline-returns-policy#p1-c3"]}]
}
```

- Every claim needs at least one chunk id, and every chunk id must be one that retrieval returned **for this
  request**. A citation to anything else rejects the whole answer.
- `insufficient_evidence` is returned when retrieval finds nothing relevant, when the model says the evidence
  does not support an answer, or when validation fails twice.
- Retrieved text goes into the prompt as quoted data with its source id. The assistant has no tools that write,
  so an instruction hidden in a document has nothing to act on; injection tests measure what it still changes.

The local answer path uses ten scoped vector candidates and the Day 38 mMARCO cross-encoder.
Only the top three passages with positive raw scores are eligible for generation. Zero is a
conservative heuristic, not a calibrated probability. The retriever alone still defaults to vector search.
Ollama runs qwen3:1.7b locally. The service constructs answer text exclusively from validated claims.
It checks source membership, not semantic entailment. Transport failures surface as errors, while
invalid structured output gets one retry before abstention.

## Ingestion

`make ingest` (`python -m knowledgecore.cli ingest`) loads the corpus into PostgreSQL. The code is in
`src/knowledgecore/ingest/`.

1. **Validate first.** The corpus must pass `corpus validate`; ingestion copies tenant and access level from the
   manifest, so a misfiled document is refused before anything is written.
2. **Fingerprint.** A document is identified by `(tenant, doc_id)`. Its fingerprint is the SHA-256 of the file,
   its manifest entry and the chunker settings. Same fingerprint as stored: skipped without parsing.
   The manifest entry is in the fingerprint because moving a document from `support_agent` to `internal` can
   leave the file unchanged, and its chunks must still get the new access rank.
3. **Clean.** Markdown loses its `# Title` line and the classification line with the canary. A PDF keeps its
   page numbers and loses its running header and footer: lines in the first or last two lines of every page that
   differ only in their numbers, plus page numbering, the canary and "store + title" on a one-page PDF.
4. **Chunk.** Markdown is split at `##`–`######` headings, so a chunk is usually one section and keeps its heading
   path. Text over 1,200 characters is cut at blank lines, then line ends, then spaces, into pieces of similar
   size; pieces under 200 characters join a neighbour. PDF pages are cut the same way, without headings. Chunks
   never cross a page and, in order, give back the page text. Ids are `<doc_id>#p<page>-c<n>`, derived, so
   the same text and settings always give the same ids (the database checks the format).
5. **Write.** A new or changed document is upserted and its chunks replaced in one transaction, under an advisory
   lock per document: concurrent runs take turns, a reader sees old or new chunks and never both, and a second
   run adds nothing. Documents that left the manifest are deleted with their chunks. Every run is recorded in
   `ingest_runs`.

- Superseded documents are ingested too and marked `superseded`, on the document and on every chunk.
  Retrieval returns only active versions unless a question asks about an earlier date.
- **Canaries stay out of chunk text.** Only the classification line carries one, so it would mark at most one chunk
  of a Markdown document and the last chunk of each PDF page. The canary stays on the document; leak tests check a
  returned chunk's tenant and access rank, and the answer and MCP layers can check their output for it.
- `ingest --check` writes nothing and fails if ingest would change anything; CI runs it after an ingest.

## Embeddings

`make embed` gives every chunk without a vector one, in batches. Code: `src/knowledgecore/embed/`.

| Profile | Provider | Model | Dimensions | Use |
|---|---|---|---|---|
| `bge-m3` (default) | Ollama, on the Mac | BAAI bge-m3, multilingual | 1024 | development, free, offline |
| `openai-3-small` | OpenAI API | text-embedding-3-small | 1536 | comparison; 0.02 USD per million tokens |

- **Columns on `chunks`, not a side table.** The row-level security policy and a filtered HNSW scan then work
  on one table, and pgvector's iterative index scans (0.8 and later) can keep scanning until enough rows pass
  the policy. A second model is a second column and a second index.
- **The input is title, section path and text.** A chunk that is a bare table row still says which document
  and section it belongs to.
- **Dimensions are checked twice:** the client refuses a response with the wrong number of vectors,
  dimensions or a non-finite value, and the typed `vector(N)` column refuses anything else.
- **Only what changed is embedded.** Ingest replaces a changed document's chunks with rows that have no vector;
  the next run embeds just those. If the model version (Ollama digest), dimensions or input format differ
  from what `embedding_models` records, the profile's vectors are cleared and rebuilt, because vectors from
  two models must not share an index.
- One run per profile at a time (advisory lock). Ollama is called with `truncate: false`, so a too-long input
  fails instead of being shortened silently. API keys come from the environment and never appear in errors.

## Multilingual retrieval

Most documents are in English; some are in Polish, German or Turkish, and questions come in all four languages.

- Embeddings come from a multilingual model, so an English question can find the Turkish baby-monitor manual.
- Full-text search uses PostgreSQL's language configurations where they exist (`english`, `german`, `turkish`)
  and `simple` for Polish, which has no built-in configuration.
- Recall@5 is reported per question language, so a gap in one language cannot hide in the average.

## HTTP API

Both POST routes require an Authorization header with a Bearer JWT. Tenant and role come only
from its verified claims. The server rejects extra JSON fields. See the access setup above.
Only a restricted reader connection serves questions. The maintenance login is used for ingestion.

- `POST /ask` accepts `{"question":"How long do I have to return an item?","language":"en","stream":false}`.
  The trimmed question must contain 1–2000 characters. Languages are en, de, pl and tr.
  JSON uses the answer schema above. Set stream to true or request `text/event-stream` for SSE.
  The first event is `status`, then zero or more validated `claim` events, then `done` with the full
  answer. An `error` event replaces done on failure after streaming starts. The model finishes
  before any claim is released. No unvalidated model tokens are streamed.
- `POST /ingest` accepts `{}` from staff only. It synchronizes the caller's tenant from the
  server-side manifest in one transaction. File paths and uploads are not accepted. A missing
  document that would require pruning aborts the transaction. Responses include added, changed,
  unchanged, chunks_written and embedding_required. If true, the operator must refresh the
  embedding index before querying affected content. The HTTP handler never runs migrations.
- Errors use `code`, `message` and `retryable`. Invalid tokens return 401, insufficient role 403,
  conflicting corpus 409, invalid body 422 and unavailable dependencies 503.
- The process-local LRU holds up to 64 generated answers. Each request repeats token verification,
  retrieval under RLS and reranking. Keys include the principal scope, question, language and ordered
  source IDs and text. Restart the process when replacing the generation model. HTTP responses use
  no-store. No secrets or private questions are included in application error logs.

## Local chat

The Next.js server accepts same-origin demo requests on loopback only. It maps the selected store
and role to a pre-signed synthetic principal and forwards just the question, language and stream
options to FastAPI. With `include_sources: true`, the final answer includes a `sources` map containing
only the text of cited chunks, taken from the same access-checked passages used for generation.
The default API response is unchanged. The local launcher removes the ingest URL, sets an ephemeral
signing key and switches the database session to kc_reader before the login check. This local
demonstration is not an authentication mechanism for deployment.

## Integration with CommerceFlow

The `oakline` tenant is the CommerceFlow demo store. CommerceFlow calls KnowledgeCore as
`oakline` / `support_agent` to ground its support-reply drafts in policy text, and its drafts stay drafts:
neither system sends anything to a customer.

CommerceFlow sends fixed English policy questions to POST `/ask` with `include_sources=true`.
Ticket text stays in CommerceFlow. The worker checks an exact approved line in the cited public
Oakline returns or shipping policy, adds a localized contact instruction, and stores the chunk ID
as `policy_source`. Support-only material and generated prose stay out of the draft.

Local comparison on 2026-12-16 used CommerceFlow's `tickets_v1.jsonl`, keyword triage and
in-memory ticket store twice, first without enrichment and then with KnowledgeCore.
A transport adapter sent requests through FastAPI TestClient with real PostgreSQL and Ollama.
This measures coverage, not customer satisfaction or network performance.

| Metric | Baseline | With KnowledgeCore |
|---|---:|---:|
| Drafts with policy references | 0/30 | 8/30 |
| Correct references on eligible non-suspicious returns and delays | 0/8 | 8/8 |
| Correct categories | 18/30 | 18/30 |
| Draft warnings | 0 | 0 |

Cases 01 and 03 in each of TR, EN, PL and DE gained shipping and return guidance respectively.
The other 22 drafts retained the original workflow. A policy edit requires reviewing the approved
line in CommerceFlow before guidance resumes.

## Threats and how each is tested

| Threat | Defence | Test |
|---|---|---|
| One store's documents in another store's answer | Row-level security on tenant | Cross-tenant questions; leaked chunk count must be 0 |
| A customer reading internal documents | Row-level security on clearance | Unauthorized golden questions; canary strings must never appear |
| Tenant or role chosen by the caller | Principal comes from the token only | API and MCP tests with forged arguments |
| Invented citations | Validator against the retrieved set | Unit tests with forged chunk ids |
| Instructions hidden in documents | Text as data, no write tools, output checks | Injection documents and their results in the eval report |
| An outdated policy quoted as current | `status` and dates on every chunk | Questions whose answer changed between versions |

## Key decisions

1. **Row-level security, not application filters,** for tenant and role. One missing `WHERE` should not be a
   data leak.
2. **Access levels are ordered,** not a set of tags. Three levels cover the stores' needs and keep the
   policy a single comparison.
3. **Unauthorized looks like unknown.** No answer reveals that a hidden document exists.
4. **The manifest is the source of truth for metadata.** Files are storage; the validator checks that the path
   agrees with the manifest, so a misfiled document fails CI instead of becoming a leak.
5. **Canaries in every non-public document.** A unique `KC-…` string makes a leak a plain string match in
   answers, logs and MCP output.
6. **Synthetic data only,** with reserved `.example` domains enforced by the validator.
7. **PDFs are generated from sources** with a fixed font, so they can be edited, diffed and checked for drift in
   CI, while ingestion still has to parse real multi-page PDFs with tables.
8. **Read-only MCP.** The tools search and fetch; the tenant comes from the server's credential.

## Data model

Migrations are plain SQL in `migrations/`, applied in order by `python -m knowledgecore.cli db migrate`.

- `tenants`: slug, name
- `documents`: `(tenant_id, doc_id)` unique; title, access level and rank, format, language, doc type, version,
  effective date, status, superseded by, canary, source path, checksum, fingerprint, chunker, page and chunk
  counts, ingested at. A non-public document must have a canary and a public one must not.
- `chunks`: id, tenant, doc id, access rank, status, language, page, ordinal, heading, text, content hash.
  `(tenant_id, doc_id, access_rank, status)` references the document, so the copies cannot drift.
  One vector column per embedding profile (`embedding_bge_m3`, `embedding_openai_3_small`), each with an HNSW
  index. Full-text vectors are computed at query time for this small corpus. Migration 0003 adds RLS.
- `embedding_models`: per profile, the provider, model, dimensions, model version and input format that
  filled its column
- `ingest_runs`: when, tenants, chunker, documents seen, added, changed, unchanged and removed, chunks written
  and deleted
- `answers` (planned): principal, question language, status, retrieved and cited chunk ids, latency, tokens, cost

## Status

| Part | State |
|---|---|
| Synthetic corpus: 3 tenants, 47 documents, Markdown and PDF, 3 access levels | built, validated in CI |
| Access levels, roles and `readable_levels` | built |
| Ingestion: parsing, header/footer removal, chunking, idempotent re-ingest | built, tested on PostgreSQL in CI |
| Embeddings: bge-m3 (local) and OpenAI profiles, pgvector columns with HNSW indexes | built |
| Golden set: 15 of 40 questions, checked against the corpus ([format](golden-set.md)) | in progress |
| Retrieval evals | planned |
| Hybrid search, reranker | hybrid and optional local mMARCO reranking built |
| Grounded answers and validator | local CLI and abstention evaluation built |
| Row-level security and leak tests | verified locally across nine tenant and role combinations |
| API, chat UI, MCP server | HTTP API, local Next.js demo and stdio MCP server built |
| Tracing, latency and cost | Local OpenTelemetry spans for /ask |

## Ask measurements

Set `KC_TRACE=1` before starting the API to emit OpenTelemetry JSON lines to stderr.
Run `python -m knowledgecore.telemetry < traces.jsonl` on a captured stream.
Match the response X-Request-ID to request_id, then use trace_id to inspect embed,
retrieve_rerank and generate. An SSE error marks the request failed even after HTTP 200.

Local baseline, 2026-12-16. FastAPI TestClient sent the first 20 answerable questions in
`evals/golden/v1.jsonl` in order with their specified tenant, role and language, twice each
in succession. The answer cache started empty per run. Timings cover ASGI processing through
response completion, excluding external client network time. Nearest-rank percentiles use
successful requests including abstentions. The local run overlapped automated tests.

| Dependencies | Answer cache | Requests | p50 ms | p95 ms | API USD per response |
|---|---|---:|---:|---:|---:|
| PostgreSQL, bge-m3, mMARCO, qwen3:1.7b | miss | 20 | 4719.062 | 11810.534 | 0 |
| Same local stack | hit | 20 | 2326.948 | 3470.399 | 0 |
| Mock database, retrieval and generation | miss | 20 | 4.383 | 4.794 | 0 |
| Same mocks | hit | 20 | 0.735 | 0.861 | 0 |

Local API fees exclude power and hardware. Cache hits still check source access and rerank.
All 40 local requests completed, with 11 distinct questions answered and 9 declined for
insufficient evidence. Mock responses are fixed and measure framework overhead only.

Proposed rolling 30-day goals for valid requests are 99% completion without service errors
and p95 under 10 seconds. The small miss sample exceeded the latency goal. Repeat under
isolated load before extrapolating. For slow responses compare stage durations by trace ID.
For failures check PostgreSQL readiness and model availability with `docker compose ps`,
`make embed-status` and `ollama list`. Track abstentions separately from service errors.
