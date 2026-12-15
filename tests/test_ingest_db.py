"""What only PostgreSQL can show: concurrent runs, schema guards, and the CLI end to end."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import psycopg
import pytest
from conftest import REPO

from knowledgecore.cli import main
from knowledgecore.ingest import IngestReport, ingest_corpus
from knowledgecore.ingest.postgres import PostgresStore
from knowledgecore.migrate import apply

pytestmark = pytest.mark.db

CORPUS = REPO / "corpus"
SOURCES = REPO / "corpus_src" / "pdf"


def test_four_concurrent_runs_write_each_document_once(pg_conninfo: str) -> None:
    ready = Barrier(4, timeout=10)

    def run() -> IngestReport:
        with PostgresStore(pg_conninfo) as store:
            ready.wait()
            return ingest_corpus(CORPUS, store, sources=SOURCES)

    with ThreadPoolExecutor(max_workers=4) as pool:
        reports = list(pool.map(lambda _: run(), range(4)))

    assert sum(report.added for report in reports) == 47
    assert sum(report.changed for report in reports) == 0
    with PostgresStore(pg_conninfo) as store:
        rows = store.chunk_rows()
        assert len(rows) == sum(report.chunks_written for report in reports)
        assert all(stats.duplicate_chunks == 0 for stats in store.stats())


def test_migrations_apply_once(pg_conninfo: str) -> None:
    assert apply(pg_conninfo) == []


@pytest.fixture
def conn(pg_conninfo: str) -> Iterator[psycopg.Connection]:
    with PostgresStore(pg_conninfo) as store:
        ingest_corpus(CORPUS, store, sources=SOURCES, tenants=["oakline"])
    with psycopg.connect(pg_conninfo, autocommit=True) as connection:
        yield connection


def insert_chunk(conn: psycopg.Connection, chunk_id: str, access_rank: int, ordinal: int = 99) -> None:
    conn.execute(
        "INSERT INTO chunks (id, tenant_id, doc_id, access_rank, status, language, page, ordinal, heading, text,"
        " content_hash) VALUES (%s, 'oakline', 'oakline-goodwill-and-refunds', %s, 'active', 'en', 1, %s, '',"
        " 'x', repeat('0', 64))",
        (chunk_id, access_rank, ordinal),
    )


def test_a_chunk_cannot_claim_a_lower_access_rank_than_its_document(conn: psycopg.Connection) -> None:
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        insert_chunk(conn, "oakline-goodwill-and-refunds#p1-c99", access_rank=0)


def test_a_chunk_id_must_be_derived_from_document_page_and_position(conn: psycopg.Connection) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_chunk(conn, "made-up-id", access_rank=1)


def test_a_document_access_change_reaches_its_chunks_in_the_database(conn: psycopg.Connection) -> None:
    conn.execute(
        "UPDATE documents SET access_level = 'internal', access_rank = 2"
        " WHERE doc_id = 'oakline-goodwill-and-refunds'"
    )
    ranks = conn.execute("SELECT DISTINCT access_rank FROM chunks WHERE doc_id = 'oakline-goodwill-and-refunds'")
    assert [row[0] for row in ranks] == [2]


def test_a_public_document_cannot_carry_a_canary(conn: psycopg.Connection) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("UPDATE documents SET canary = 'KC-0000000000' WHERE doc_id = 'oakline-returns-policy'")


def test_cli_ingest_twice_then_check_and_stats(pg_conninfo: str, capsys: pytest.CaptureFixture[str]) -> None:
    args = ["--database-url", pg_conninfo, "--corpus-dir", str(CORPUS), "--sources-dir", str(SOURCES)]
    assert main(["ingest", *args]) == 0
    assert "47 added" in capsys.readouterr().out
    assert main(["ingest", *args]) == 0
    assert "0 added, 0 changed, 47 unchanged, 0 removed; chunks: 0 written, 0 deleted" in capsys.readouterr().out
    assert main(["ingest", "--check", *args]) == 0
    assert main(["db", "stats", "--database-url", pg_conninfo]) == 0
    last = capsys.readouterr().out.strip().splitlines()[-1].split()
    assert last[0] == "all" and last[1] == "47" and last[-1] == "0"
