"""Command line.

    python -m knowledgecore.cli corpus validate|stats|build-pdfs [--check]
    python -m knowledgecore.cli chunks <doc_id>             how one document is chunked (no database)
    python -m knowledgecore.cli db migrate|stats            needs KC_DATABASE_URL or --database-url
    python -m knowledgecore.cli ingest [--tenant T] [--check]
    python -m knowledgecore.cli golden check|show              the golden questions against the corpus
    python -m knowledgecore.cli embed [--profile P] [--status] vectors for chunks that have none
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

import psycopg

from .corpus import ACCESS_ORDER, CorpusError, DocFormat, DocStatus, load_corpus
from .embed import DEFAULT_PROFILE, PROFILES, EmbeddingError
from .evals.golden import GOLDEN_FILE, GoldenError
from .validate import validate_corpus

DATABASE_ENV = "KC_DATABASE_URL"


def _print_table(header: Sequence[str], rows: Sequence[Sequence[str | int]]) -> None:
    table: list[list[str | int]] = [list(header), *[list(row) for row in rows]]
    widths = [max(len(str(row[i])) for row in table) for i in range(len(header))]
    for row in table:
        print("  ".join(str(cell).ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip())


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
    _print_table(header, [*rows, totals])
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


def _chunks(args: argparse.Namespace) -> int:
    from .ingest import ChunkSettings, chunk_pages, extract_pages

    corpus = load_corpus(args.corpus_dir)
    try:
        doc = corpus.get(args.doc_id)
    except KeyError:
        print(f"no document {args.doc_id!r} in the manifest", file=sys.stderr)
        return 1
    settings = ChunkSettings()
    pages = extract_pages(corpus, doc)
    chunks = chunk_pages(doc.id, doc.format, pages, settings)
    print(f"{doc.id}: {len(pages)} page(s), {len(chunks)} chunk(s), chunker {settings.name}")
    for chunk in chunks:
        print(f"\n--- {chunk.id} | {chunk.heading or '(no heading)'} | {len(chunk.text)} chars")
        print(chunk.text)
    return 0


def _database_url(args: argparse.Namespace) -> str:
    url = args.database_url or os.environ.get(DATABASE_ENV)
    if not url:
        raise SystemExit(f"Set {DATABASE_ENV} or pass --database-url (make db-up starts a local database).")
    return str(url)


def _migrate(args: argparse.Namespace) -> int:
    from .migrate import apply

    applied = apply(_database_url(args))
    print(f"applied {', '.join(applied)}" if applied else "OK: no pending migrations")
    return 0


def _db_stats(args: argparse.Namespace) -> int:
    from .ingest.postgres import PostgresStore

    with PostgresStore(_database_url(args)) as store:
        stats = store.stats()
    rows: list[list[str | int]] = [
        [s.tenant_id, s.documents, s.superseded, s.chunks, s.duplicate_chunks] for s in stats
    ]
    totals: list[str | int] = ["all", *[sum(int(row[i]) for row in rows) for i in range(1, 5)]]
    _print_table(["tenant", "documents", "superseded", "chunks", "duplicate chunks"], [*rows, totals])
    return 0


def _ingest(args: argparse.Namespace) -> int:
    from .ingest import IngestError, ParseError, ingest_corpus, pending_changes
    from .ingest.postgres import PostgresStore

    tenants = args.tenant or None
    with PostgresStore(_database_url(args)) as store:
        try:
            if args.check:
                changes = pending_changes(args.corpus_dir, store, tenants=tenants)
                for change in changes:
                    print(change)
                print(f"{len(changes)} pending change(s)" if changes else "OK: the database matches the corpus")
                return 1 if changes else 0
            report = ingest_corpus(args.corpus_dir, store, tenants=tenants, sources=args.sources_dir)
        except (IngestError, ParseError) as exc:
            print(exc, file=sys.stderr)
            return 1
    print(report.summary())
    return 0


def _embed(args: argparse.Namespace) -> int:
    from .embed import EmbeddingStore, embed_chunks, embedding_status, make_embedder
    from .ingest.postgres import PostgresStore

    with PostgresStore(_database_url(args)) as store:
        embeddings = EmbeddingStore(store.conn)
        if args.status:
            print(f"pgvector {embeddings.pgvector_version() or 'is not installed'}")
            rows: list[list[str | int]] = [
                [
                    status.profile.name,
                    status.profile.provider,
                    status.profile.model,
                    status.profile.dimensions,
                    (status.version or "-")[:19],
                    f"{status.with_vector}/{status.total}",
                    ",".join(str(size) for size in status.stored_dimensions) or "-",
                    "hnsw" if status.hnsw_index else "MISSING",
                ]
                for status in embedding_status(embeddings)
            ]
            header = ["profile", "provider", "model", "dims", "version", "vectors", "stored dims", "index"]
            _print_table(header, rows)
            return 0
        embedder = make_embedder(PROFILES[args.profile])
        report = embed_chunks(embeddings, embedder, limit=args.limit, batch_size=args.batch_size)
    print(report.summary())
    return 0


def _golden_check(args: argparse.Namespace) -> int:
    from .evals.golden import ChunkIndex, check_golden, load_golden, summary

    questions = load_golden(args.file)
    problems = check_golden(questions, ChunkIndex(load_corpus(args.corpus_dir)))
    if problems:
        for problem in problems:
            print(problem)
        print(f"{len(problems)} problem(s)", file=sys.stderr)
        return 1
    print(f"OK: {len(questions)} questions in {args.file}")
    for name, counts in summary(questions).items():
        print(f"{name}: " + ", ".join(f"{key} {n}" for key, n in counts.most_common()))
    return 0


def _golden_show(args: argparse.Namespace) -> int:
    from .evals.golden import ChunkIndex, evidence_chunk_ids, load_golden

    index = ChunkIndex(load_corpus(args.corpus_dir))
    for question in load_golden(args.file):
        print(f"{question.id}  {question.tenant}/{question.role}  {question.language}  {question.kind}")
        print(f"    {question.question}")
        for chunk_id in evidence_chunk_ids(question, index):
            print(f"    evidence  {chunk_id}")
        for chunk_id in evidence_chunk_ids(question, index, hidden=True):
            print(f"    hidden    {chunk_id}")
    return 0


def _add_corpus_dirs(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--corpus-dir", type=Path, default=Path("corpus"))
    parser.add_argument("--sources-dir", type=Path, default=Path("corpus_src/pdf"))


def build_parser() -> argparse.ArgumentParser:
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
        _add_corpus_dirs(action)
        action.set_defaults(handler=handler)
        if name == "build-pdfs":
            action.add_argument("--check", action="store_true", help="only report PDFs that are out of date")

    chunks = commands.add_parser("chunks", help="print how one document is chunked")
    chunks.add_argument("doc_id")
    _add_corpus_dirs(chunks)
    chunks.set_defaults(handler=_chunks)

    db = commands.add_parser("db", help="the PostgreSQL database")
    db_actions = db.add_subparsers(dest="action", required=True)
    for name, handler, help_text in (
        ("migrate", _migrate, "apply pending migrations/*.sql"),
        ("stats", _db_stats, "documents and chunks per tenant, and duplicate chunks"),
    ):
        action = db_actions.add_parser(name, help=help_text)
        action.add_argument("--database-url", help=f"default: ${DATABASE_ENV}")
        action.set_defaults(handler=handler)

    ingest = commands.add_parser("ingest", help="load the corpus into PostgreSQL; unchanged documents are skipped")
    _add_corpus_dirs(ingest)
    ingest.add_argument("--database-url", help=f"default: ${DATABASE_ENV}")
    ingest.add_argument("--tenant", action="append", help="only this tenant (repeatable)")
    ingest.add_argument("--check", action="store_true", help="write nothing; fail if ingest would change anything")
    ingest.set_defaults(handler=_ingest)

    embed = commands.add_parser("embed", help="embed the chunks that have no vector yet")
    embed.add_argument("--database-url", help=f"default: ${DATABASE_ENV}")
    embed.add_argument("--profile", choices=sorted(PROFILES), default=DEFAULT_PROFILE)
    embed.add_argument("--batch-size", type=int, help="chunks per request (default: the profile's)")
    embed.add_argument("--limit", type=int, help="embed at most this many chunks")
    embed.add_argument("--status", action="store_true", help="show vectors, dimensions and indexes; embed nothing")
    embed.set_defaults(handler=_embed)

    golden = commands.add_parser("golden", help="the golden question set")
    golden_actions = golden.add_subparsers(dest="action", required=True)
    for name, handler, help_text in (
        ("check", _golden_check, "check every question against the corpus and count them"),
        ("show", _golden_show, "list the questions and the chunks that hold their evidence"),
    ):
        action = golden_actions.add_parser(name, help=help_text)
        action.add_argument("--file", type=Path, default=GOLDEN_FILE)
        _add_corpus_dirs(action)
        action.set_defaults(handler=handler)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.handler(args))
    except (CorpusError, GoldenError, EmbeddingError) as exc:
        print(exc, file=sys.stderr)
        return 1
    except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn) as exc:
        print(f"{exc.diag.message_primary}: run make migrate first", file=sys.stderr)
        return 1
    except psycopg.OperationalError as exc:
        print(f"cannot reach the database ({str(exc).splitlines()[0]}); is it running? make db-up", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
