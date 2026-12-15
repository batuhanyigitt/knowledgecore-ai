# KnowledgeCore AI

A multi-tenant support knowledge assistant for online stores. It answers questions about return policies,
shipping rules, product manuals and internal procedures **from each store's own documents**, cites the passage
behind every claim, enforces who may read what **in the database**, and says "insufficient evidence" instead of
guessing.

> **Status: in development.** Corpus, ingestion and embeddings (pgvector, HNSW) are in place; retrieval evals next.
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
```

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
  evals/                golden set loader and checker
tests/                  unit tests, checks on the committed corpus, PostgreSQL tests (marked db)
```

## Roadmap

- [x] **Day 28**: repository, architecture, synthetic corpus (3 tenants, 47 documents, Markdown and PDF, 3 access
  levels) with a validator in CI
- [x] **Day 29**: ingestion: PDF and Markdown parsing, header and footer removal, section chunking, metadata,
  fingerprints, idempotent re-ingest (a second run writes nothing; concurrent runs write each document once)
- [ ] **Day 30 · 35**: golden set v1: 40 questions (answerable, unanswerable, unauthorized by role); the first
  15 are in [evals/golden/v1.jsonl](evals/golden/v1.jsonl), checked against the corpus in CI
- [x] **Day 34**: embedding adapter (local bge-m3 through Ollama, OpenAI text-embedding-3-small), pgvector
  columns with HNSW indexes, dimensions checked in code and by the column type
- [ ] **Day 35**: retrieval eval: recall@k, MRR, latency, one command
- [ ] **Day 37**: hybrid search (full-text + vector, reciprocal rank fusion), chunking comparison
- [ ] **Day 38**: reranker, metadata filters, recall@5 per question language
- [ ] **Day 41**: grounded answers: claims bound to chunk ids, `insufficient_evidence`, citation validator
- [ ] **Day 42**: LLM-as-judge for groundedness and correctness, calibrated on 20 human labels
- [ ] **Day 43**: access control with row-level security; leaked chunks across tenants and roles: 0
- [ ] **Day 44**: prompt-injection documents and their results
- [ ] **Day 45**: API: `/ingest`, `/ask` with streaming, authentication
- [ ] **Day 48**: Next.js chat with clickable sources and a role switcher
- [ ] **Day 49**: read-only MCP server, scoped to the tenant
- [ ] **Day 50**: tracing, p50/p95 latency, cost per answer
- [ ] **Day 51**: CommerceFlow support drafts grounded in KnowledgeCore, before/after measured
- [ ] **Day 52**: deploy, eval report, demo, `v0.1`

## Data

All stores, people, products, prices and incidents are invented. Domains use the reserved `.example` TLD;
the validator fails on any other email domain or URL host. The PDFs use DejaVu Sans
([licence](corpus_src/fonts/LICENSE-DejaVu.txt)).
