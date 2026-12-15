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
| `retrieval` | Vector, full-text and hybrid search, reranking, metadata filters | filter by tenant or role in Python | planned |
| `answer` | Prompt, structured output, citation validator | call any tool that writes | planned |
| `api` | Auth, principal from the token, `/ingest`, `/ask` (SSE) | take tenant or role from the request body | planned |
| `mcp` | Read-only MCP tools `search_knowledge`, `get_document` | accept a tenant as a tool argument | planned |
| `evals` | Golden set, retrieval metrics, judge, leak and injection tests | run against live models in CI | planned |

## Access control in the database

Filtering by tenant in application code works until one query forgets it. KnowledgeCore enforces access with
PostgreSQL row-level security, so a forgotten filter returns nothing instead of another store's data.

```sql
-- sketch; the policy comes with the access-control migration (Day 43)
ALTER TABLE chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE chunks FORCE ROW LEVEL SECURITY;

CREATE POLICY principal_can_read ON chunks FOR SELECT
USING (
    tenant_id = current_setting('app.tenant_id', true)
    AND access_rank <= current_setting('app.clearance_rank', true)::int
);
```

- Each request opens a transaction and sets `app.tenant_id` and `app.clearance_rank` with `SET LOCAL`, so the
  values die with the transaction and cannot leak to the next request on a pooled connection.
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

## Integration with CommerceFlow

The `oakline` tenant is the CommerceFlow demo store. CommerceFlow calls KnowledgeCore as
`oakline` / `support_agent` to ground its support-reply drafts in policy text, and its drafts stay drafts:
neither system sends anything to a customer.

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
  index; `tsvector` (Day 37) and row-level security (Day 43) come in later migrations.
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
| Hybrid search, reranker | planned |
| Grounded answers and validator | planned |
| Row-level security and leak tests | planned |
| API, chat UI, MCP server | planned |
| Tracing, latency and cost | planned |
