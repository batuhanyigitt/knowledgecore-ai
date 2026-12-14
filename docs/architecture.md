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
| `ingest` | Parse, chunk, checksum, upsert documents and chunks | decide access (it copies it from the manifest) | planned |
| `retrieval` | Vector, full-text and hybrid search, reranking, metadata filters | filter by tenant or role in Python | planned |
| `answer` | Prompt, structured output, citation validator | call any tool that writes | planned |
| `api` | Auth, principal from the token, `/ingest`, `/ask` (SSE) | take tenant or role from the request body | planned |
| `mcp` | Read-only MCP tools `search_knowledge`, `get_document` | accept a tenant as a tool argument | planned |
| `evals` | Golden set, retrieval metrics, judge, leak and injection tests | run against live models in CI | planned |

## Access control in the database

Filtering by tenant in application code works until one query forgets it. KnowledgeCore enforces access with
PostgreSQL row-level security, so a forgotten filter returns nothing instead of another store's data.

```sql
-- sketch; the real migration comes with ingestion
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
  Changing a document's access level means re-ingesting it, which the checksum logic does anyway.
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

- A document is identified by `(tenant, doc_id)`; its content by the SHA-256 of the file.
- Re-ingesting an unchanged file does nothing. A changed file replaces its chunks in one transaction, so a
  reader sees either the old or the new version, never half of each.
- Metadata on every chunk: tenant, doc id, page (PDFs), access level, language, doc type, version, status.
- Superseded documents are ingested too and marked `superseded`. Retrieval returns only active versions unless
  a question asks about an earlier date.
- PDFs repeat a header and footer on every page; ingestion strips them so they do not dominate every chunk.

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

## Data model (planned for ingestion)

- `tenants` — slug, name
- `documents` — `(tenant_id, doc_id)` unique; title, access level and rank, format, language, doc type, version,
  effective date, status, superseded by, checksum, ingested at
- `chunks` — id, tenant, doc id, access rank, page, ordinal, text, `tsvector`, embedding, embedding model;
  row-level security
- `ingest_runs` — when, documents seen, changed and skipped, chunks written
- `answers` — principal, question language, status, retrieved and cited chunk ids, latency, tokens, cost

## Status

| Part | State |
|---|---|
| Synthetic corpus: 3 tenants, 47 documents, Markdown and PDF, 3 access levels | built, validated in CI |
| Access levels, roles and `readable_levels` | built |
| Ingestion, embeddings, pgvector | next |
| Golden set and retrieval evals | planned |
| Hybrid search, reranker | planned |
| Grounded answers and validator | planned |
| Row-level security and leak tests | planned |
| API, chat UI, MCP server | planned |
| Tracing, latency and cost | planned |
