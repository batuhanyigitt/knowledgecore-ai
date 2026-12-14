"""Command line: ``python -m knowledgecore.cli corpus validate|stats|build-pdfs``."""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from .corpus import ACCESS_ORDER, CorpusError, DocFormat, DocStatus, load_corpus
from .validate import validate_corpus


def _validate(args: argparse.Namespace) -> int:
    problems = validate_corpus(args.corpus_dir, args.sources_dir)
    if problems:
        for problem in problems:
            print(problem)
        print(f"{len(problems)} problem(s)", file=sys.stderr)
        return 1
    corpus = load_corpus(args.corpus_dir)
    print(f"OK: {len(corpus.documents)} documents, {len(corpus.tenants)} tenants")
    return 0


def _stats(args: argparse.Namespace) -> int:
    corpus = load_corpus(args.corpus_dir)
    header = ["tenant", *[level.value for level in ACCESS_ORDER], *[f.value for f in DocFormat], "superseded", "total"]
    rows: list[list[str | int]] = []
    for slug in corpus.tenants:
        docs = [doc for doc in corpus.documents if doc.tenant == slug]
        levels = Counter(doc.access_level for doc in docs)
        formats = Counter(doc.format for doc in docs)
        superseded = sum(doc.status is DocStatus.SUPERSEDED for doc in docs)
        rows.append(
            [slug, *[levels[level] for level in ACCESS_ORDER], *[formats[f] for f in DocFormat], superseded, len(docs)]
        )
    totals: list[str | int] = ["all", *[sum(int(row[i]) for row in rows) for i in range(1, len(header))]]
    table: list[list[str | int]] = [list(header), *rows, totals]
    widths = [max(len(str(row[i])) for row in table) for i in range(len(header))]
    for row in table:
        print("  ".join(str(cell).ljust(width) for cell, width in zip(row, widths, strict=True)))
    languages = Counter(doc.language for doc in corpus.documents)
    doc_types = Counter(doc.doc_type for doc in corpus.documents)
    print("languages:", ", ".join(f"{code} {n}" for code, n in languages.most_common()))
    print("doc types:", ", ".join(f"{name} {n}" for name, n in doc_types.most_common()))
    return 0


def _build_pdfs(args: argparse.Namespace) -> int:
    try:
        from .pdfgen import build_corpus_pdfs, stale_pdfs
    except ImportError:
        print("Building PDFs needs reportlab: pip install -e '.[corpus]'", file=sys.stderr)
        return 2
    corpus = load_corpus(args.corpus_dir)
    if args.check:
        stale = stale_pdfs(corpus, args.sources_dir)
        for doc_id in stale:
            print(f"{doc_id}: PDF does not match its source; run make corpus-pdfs")
        if not stale:
            print("OK: every PDF matches its source")
        return 1 if stale else 0
    for path in build_corpus_pdfs(corpus, args.sources_dir):
        print(f"wrote {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="knowledgecore")
    commands = parser.add_subparsers(dest="command", required=True)
    corpus = commands.add_parser("corpus", help="the synthetic document set")
    actions = corpus.add_subparsers(dest="action", required=True)
    for name, handler, help_text in (
        ("validate", _validate, "check the corpus against its manifest"),
        ("stats", _stats, "count documents by tenant, access level and format"),
        ("build-pdfs", _build_pdfs, "build the PDFs from corpus_src/pdf"),
    ):
        action = actions.add_parser(name, help=help_text)
        action.add_argument("--corpus-dir", type=Path, default=Path("corpus"))
        action.add_argument("--sources-dir", type=Path, default=Path("corpus_src/pdf"))
        action.set_defaults(handler=handler)
        if name == "build-pdfs":
            action.add_argument("--check", action="store_true", help="only report PDFs that are out of date")
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except CorpusError as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
