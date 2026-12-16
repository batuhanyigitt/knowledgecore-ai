.PHONY: demo install test lint check corpus-validate corpus-stats corpus-pdfs corpus-pdfs-check db-up db-down migrate ingest db-stats test-db golden eval eval-answers eval-injection compare rerank embed embed-status

# The local database from docker-compose.yml. Set KC_DATABASE_URL to use another one.
KC_DATABASE_URL ?= postgresql://knowledgecore:knowledgecore@127.0.0.1:5433/knowledgecore
KC_TEST_DATABASE_URL ?= postgresql://knowledgecore:knowledgecore@127.0.0.1:5433/knowledgecore_test
export KC_DATABASE_URL

install:  ## create venv and install the package with dev tools
	python3.12 -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"

test:  ## unit tests; the PostgreSQL ones skip unless KC_TEST_DATABASE_URL is set (make test-db)
	python -m pytest

lint:
	ruff check . && mypy src

corpus-validate:  ## check every document against corpus/manifest.toml
	python -m knowledgecore.cli corpus validate

corpus-stats:  ## documents by tenant, access level and format
	python -m knowledgecore.cli corpus stats

corpus-pdfs:  ## rebuild the PDFs from corpus_src/pdf (needs the corpus extra)
	python -m knowledgecore.cli corpus build-pdfs

corpus-pdfs-check:  ## fail if a PDF no longer matches its source
	python -m knowledgecore.cli corpus build-pdfs --check

db-up:  ## start PostgreSQL with pgvector on 127.0.0.1:5433 and wait until it is ready
	docker compose up -d --wait db

db-down:  ## stop it; the data volume stays
	docker compose down

migrate:  ## apply migrations/*.sql
	python -m knowledgecore.cli db migrate

ingest: migrate  ## load the corpus; a second run writes nothing
	python -m knowledgecore.cli ingest

embed: migrate  ## vectors for chunks that have none (local bge-m3 through Ollama: ollama pull bge-m3)
	python -m knowledgecore.cli embed

embed-status:  ## vectors per embedding profile, their dimensions, the HNSW indexes, the pgvector version
	python -m knowledgecore.cli embed --status

db-stats:  ## documents and chunks per tenant, and duplicate chunks
	python -m knowledgecore.cli db stats

test-db:  ## the PostgreSQL tests on knowledgecore_test; each test uses its own schema
	docker compose exec -T db createdb -U knowledgecore knowledgecore_test 2>/dev/null || true
	KC_TEST_DATABASE_URL=$(KC_TEST_DATABASE_URL) python -m pytest -m db

eval-injection:  ## check document instructions with the local model
	python -m knowledgecore.cli eval-injection

eval-answers:  ## measure abstention with local Ollama
	python -m knowledgecore.cli eval-answers

rerank:  ## compare vector baseline with local mMARCO reranking
	python -m knowledgecore.cli eval
	python -m knowledgecore.cli eval --rerank

compare:  ## compare vector and hybrid search at two chunk sizes
	python -m knowledgecore.cli eval --compare

eval:  ## measure local vector retrieval against the golden set
	python -m knowledgecore.cli eval

golden:  ## check the golden questions against the corpus and count them
	python -m knowledgecore.cli golden check

check: lint test corpus-validate corpus-pdfs-check  ## everything CI runs without a database


demo:  ## loopback-only synthetic store demo after building web/
	python web/demo.py
