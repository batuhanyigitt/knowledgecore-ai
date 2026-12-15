.PHONY: install test lint check corpus-validate corpus-stats corpus-pdfs corpus-pdfs-check

install:  ## create venv and install the package with dev tools
	python3.12 -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"

test:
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

check: lint test corpus-validate corpus-pdfs-check  ## everything CI runs
