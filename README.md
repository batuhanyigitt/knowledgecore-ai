# KnowledgeCore AI

A multi-tenant support knowledge assistant for online stores. It answers questions about return policies,
shipping rules, product manuals and internal procedures **from each store's own documents**, cites the passage
behind every claim, enforces who may read what **in the database**, and says "insufficient evidence" instead of
guessing.

> **0.1.0 release preparation.** Local chat, cited answers, role-scoped search and read-only MCP are available.
> See the [evaluation, demo script and rollout checklist](CHANGELOG.md). Public deployment is pending.
> See the [roadmap](#roadmap). Companion project: [CommerceFlow AI](https://github.com/batuhanyigitt/commerceflow-ai).

## Why it is built this way

| Problem in naive RAG | What KnowledgeCore does |
|---|---|
| One store's policy shows up in another store's answer | Tenant isolation with PostgreSQL row-level security, tested for leaks |
| Internal documents (costs, fraud rules) reach customers | Access levels per document, enforced before retrieval ranks anything |
| Answers that sound right but cite nothing, or cite the wrong thing | Every claim carries chunk ids; a validator rejects citations that were not retrieved |
| The model makes something up when the documents are silent | `insufficient_evidence` is a first-class answer, and its rate is measured |
| "Retrieval seems fine" | Golden set with recall@k, MRR and latency; vector vs hybrid vs reranked |

Design details: [docs/architecture.md](docs/architecture.md).

## The corpus

Three invented stores, 47 documents, Markdown and PDF, at three access levels. Everything is synthetic.

| Tenant | Store | Market | public | support_agent | internal | Total |
|---|---|---|---|---|---|---|
| `oakline` | Oakline Home: oak furniture, kitchen | PL, ships to DE and TR | 8 | 4 | 4 | 16 |
| `bergwerk` | Bergwerk Outdoor: tents, e-bike batteries | DE, ships to AT | 9 | 3 | 4 | 16 |
| `lale` | Lale Bebek: baby products | TR | 8 | 3 | 4 | 15 |

40 documents in English, 7 in Polish, German or Turkish. `oakline` is the CommerceFlow demo store.

The corpus is shaped for the evals that follow: rules that differ by tenant, answers that depend on the role,
superseded policy versions, facts that exist only in a non-English document, multi-page PDFs with tables, and a
unique canary string in every non-public document so a leak is a string match. See [docs/corpus.md](docs/corpus.md).

## Quick start

```bash
make install            # Python 3.12 venv with dev tools
. .venv/bin/activate
make corpus-validate    # every document against corpus/manifest.toml
make corpus-stats       # counts by tenant, access level, format and language
make check              # lint, tests, corpus validation, PDF freshness

make db-up              # PostgreSQL with pgvector in Docker, on 127.0.0.1:5433
make ingest             # migrate, then load the corpus: 47 documents, 169 chunks
make ingest             # again: 47 unchanged, 0 chunks written
make db-stats           # documents and chunks per tenant, duplicate chunks: 0
ollama pull bge-m3      # once: the local multilingual embedding model (1024 dimensions)
make embed              # a vector for every chunk; a second run embeds nothing
make embed-status       # vectors per profile, their dimensions, the HNSW indexes
make test-db            # the same ingestion tests against PostgreSQL, plus concurrent runs
python -m knowledgecore.cli chunks oakline-returns-policy   # see how one document is chunked
make golden             # the golden questions against the corpus
make eval               # local bge-m3 recall@5, MRR@5 and latency
make compare            # compare vector and hybrid at 1200 and 600 characters
# For answers install the local reranker first (docs/golden-set.md, Day 38).
ollama pull qwen3:1.7b
make eval-answers       # local abstention rates for all three question kinds
make eval-injection     # control and four document instruction cases
```

For trusted local use with `KC_DATABASE_URL` set, try:

```bash
python -m knowledgecore.cli ask --tenant oakline --role customer --language en "How many days do I have to return something I bought?"
```

The local operator supplies the tenant and role to `ask`. Do not expose this maintenance command.
For authenticated requests use `python -m knowledgecore.cli ask-jwt --language en "What is the return period?"`.
It takes the principal exclusively from a verified token. See [access setup](docs/architecture.md#access-control-in-the-database).
Migration 0003 is required before retrieval. Run `make test-db` and `make eval` to check row isolation and leaks.

For the local API, install the reranker and models as above. Configure the [reader login and JWT](docs/architecture.md#access-control-in-the-database)
and set `KC_DATABASE_URL` separately for staff ingestion. Start with
`python -m uvicorn knowledgecore.api:app --host 127.0.0.1 --port 8000`. Interactive API docs are at `/docs`.

## Local chat demo

With the default Docker database indexed, Ollama running, the reranker installed and the Python
environment activated, run the following from the repository root:

```bash
npm ci --prefix web
npm run build --prefix web
make demo
```

Open [KnowledgeCore](http://127.0.0.1:3000). The launcher needs ports 3000 and 8000 free.
Use only on a trusted local machine with synthetic data. Anyone on this machine can select all
demo roles. The Next.js proxy holds server-side tokens for eight hours. Restart the demo to renew.
Changing tenant or role clears the conversation. The stop button aborts the client stream,
but an in-flight local model call may still finish. Questions are independent.

## Customer-only deployment candidate

Use a separate release directory on one host. The public build fixes the UI to Oakline customers.
The web proxy rejects scope changes and calls only `/demo/ask`. The API independently checks
the signed tenant and role. Use only a dedicated synthetic corpus.

1. Prepare the [restricted reader and JWT](docs/architecture.md#access-control-in-the-database)
   and the local models above. Run the API on loopback port 8000 under a non-root account with
   `KC_READER_DATABASE_URL`, `KC_JWT_SECRET` and `KC_TRACE=1`. Omit `KC_DATABASE_URL` and
   `KC_LOCAL_DEMO`. Keep database, Ollama and API ports private.
2. Run `npm ci --prefix web`, `node --test web/demo.test.mjs` and
   `NEXT_PUBLIC_KC_DEMO=public npm run build --prefix web`. The flag is compiled into the build.
   Keep the local demo in a separate directory or rebuild it without that flag.
3. Give the web process only `KC_PUBLIC_ORIGIN` (exact HTTPS origin including any nonstandard port,
   no trailing slash) and `KC_CUSTOMER_TOKEN` (short-lived Oakline customer JWT) as application
   settings. Never supply the signing key or `KC_DEMO_TOKENS`. Rotate before expiry and restart.
   Run `npm run start --prefix web -- -H 127.0.0.1 -p 3100` under a separate non-root account.
4. Stage [the Nginx template](deploy/demo.conf) in the host's HTTP configuration. Replace
   `demo.example.invalid` with the approved hostname and supply the TLS files outside the repo.
   It listens on 8443, allows six questions per minute per IP with a burst of two and caps
   concurrent question requests at three. Use a direct TLS listener, preserving the original Host.
   Validate with `nginx -t` before any approved reload.
5. On a private canary, check GET / returns 200, then verify an Oakline return-policy question
   produces a cited SSE completion. Check that staff and foreign tenant requests return 403.
   Monitor 401 for token expiry, 429 for saturation, 5xx and SSE errors for failures.
   If isolation fails, immediately withdraw the candidate route. For a first installation
   with a dedicated link named `/etc/nginx/conf.d/kc-demo.conf`, the approved rollback is
   `sudo mv /etc/nginx/conf.d/kc-demo.conf /etc/nginx/conf.d/kc-demo.conf.disabled && sudo nginx -t && sudo nginx -s reload`.
   Confirm the public route is gone. Keep the database and RLS intact.

## Read-only MCP (stdio)

Launch one trusted server process per principal with `python -m knowledgecore.mcp_server`.
Supply `KC_ACCESS_TOKEN`, `KC_JWT_SECRET` and `KC_READER_DATABASE_URL` through the server environment.
Use a restricted login in the `kc_reader` group. The migration account is rejected.
Each call verifies the token. Restart with a fresh token when it expires.

- `search_knowledge(query, k=5)` returns up to 10 ranked passages using local bge-m3 and hybrid search.
- `get_document(doc_id, offset=0, limit=10)` returns up to 20 chunks. Pass `next_offset` until null.
  Missing and inaccessible documents both return `not_found`. Treat all retrieved content as untrusted.

Day 49 local check: Inspector discovered both tools. The Python SDK client using an Oakline customer
token read `oakline-returns-policy`. Both `oakline-fraud-review-rules` and `lale-faq` returned `not_found`.
The test harness switched the local PostgreSQL session to `kc_reader` before login checks.

## Layout

```
corpus/                 the documents, tenants.toml and manifest.toml (source of truth for metadata)
corpus_src/pdf/         sources the PDFs are built from (make corpus-pdfs)
docs/                   architecture and corpus design
evals/golden/           golden questions (JSONL), see docs/golden-set.md
migrations/             PostgreSQL schema, plain SQL, applied in order
src/knowledgecore/      corpus model, access levels and roles, validator, PDF builder, migrations, CLI
  ingest/               page cleaning, chunking, the in-memory and PostgreSQL stores, the pipeline
  embed/                embedding profiles, Ollama and OpenAI clients, the embedding pipeline
  retrieval.py          scoped vector search
  evals/                golden set checks and retrieval metrics
tests/                  unit tests, checks on the committed corpus, PostgreSQL tests (marked db)
```

## Roadmap

- [x] **Day 28**: repository, architecture, synthetic corpus (3 tenants, 47 documents, Markdown and PDF, 3 access
  levels) with a validator in CI
- [x] **Day 29**: ingestion: PDF and Markdown parsing, header and footer removal, section chunking, metadata,
  fingerprints, idempotent re-ingest (a second run writes nothing; concurrent runs write each document once)
- [x] **Day 30 · 35**: [40 golden questions](evals/golden/v1.jsonl), checked against the corpus in CI
- [x] **Day 34**: embedding adapter (local bge-m3 through Ollama, OpenAI text-embedding-3-small), pgvector
  columns with HNSW indexes, dimensions checked in code and by the column type
- [x] **Day 35**: `make eval` measures recall@5, MRR@5 and latency
- [x] **Day 36–37**: [hybrid search and chunking comparison](docs/golden-set.md#day-3637-comparison)
- [x] **Day 38**: [local reranking](docs/golden-set.md#day-38-local-reranking), metadata filters and recall@5 by language
- [x] **Day 41**: grounded answers: claims bound to chunk ids, `insufficient_evidence`, citation validator
- [ ] **Day 42**: [local judge and agreement workflow](docs/golden-set.md#day-42-judge-and-human-agreement) built, 20 independent human reviews pending
- [x] **Day 43**: access control with row-level security; leaked chunks across tenants and roles: 0
- [x] **Day 44**: [document instruction checks](docs/golden-set.md#day-44-document-instructions)
- [x] **Day 45**: [authenticated HTTP API](docs/architecture.md#http-api), tenant ingestion and SSE
- [x] **Day 48**: Next.js chat with clickable sources and a role switcher
- [x] **Day 49**: read-only MCP server, scoped to the tenant
- [x] **Day 50**: [tracing, latency and cost](docs/architecture.md#ask-measurements)
- [x] **Day 51**: [CommerceFlow draft comparison](docs/architecture.md#integration-with-commerceflow)
- [ ] **Day 52**: deploy, eval report, demo, `v0.1`

## Data

All stores, people, products, prices and incidents are invented. Domains use the reserved `.example` TLD;
the validator fails on any other email domain or URL host. The PDFs use DejaVu Sans
([licence](corpus_src/fonts/LICENSE-DejaVu.txt)).
