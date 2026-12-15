from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from knowledgecore.corpus import canary_for
from knowledgecore.ingest import MemoryStore, Store
from knowledgecore.ingest.postgres import PostgresStore
from knowledgecore.migrate import apply

REPO = Path(__file__).resolve().parents[1]

TENANT: dict[str, Any] = {
    "slug": "acme",
    "name": "Acme Test Store",
    "country": "PL",
    "city": "Poznań",
    "timezone": "Europe/Warsaw",
    "currencies": ["PLN"],
    "ships_to": ["PL"],
    "languages": ["en", "pl"],
    "categories": ["things"],
    "support_email": "help@acme.example",
}


def _toml_value(value: Any) -> str:
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    raise TypeError(value)


def _toml_tables(name: str, entries: list[dict[str, Any]]) -> str:
    out = []
    for entry in entries:
        out.append(f"[[{name}]]")
        out.extend(f"{key} = {_toml_value(value)}" for key, value in entry.items())
        out.append("")
    return "\n".join(out)


def doc_entry(doc_id: str, access_level: str = "public", **overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": doc_id,
        "tenant": "acme",
        "access_level": access_level,
        "format": "md",
        "title": f"Title of {doc_id}",
        "doc_type": "policy",
        "language": "en",
        "version": "1",
        "effective_date": date(2026, 1, 1),
    }
    if access_level != "public":
        entry["canary"] = canary_for(doc_id)
    entry.update(overrides)
    return entry


def md_text(entry: dict[str, Any], body: str = "Some text.") -> str:
    lines = [f"# {entry['title']}", ""]
    if entry.get("canary"):
        lines += [f"> Internal · Ref {entry['canary']}", ""]
    return "\n".join([*lines, body, ""])


CorpusFactory = Callable[..., Path]


@pytest.fixture
def make_corpus(tmp_path: Path) -> CorpusFactory:
    """Writes a corpus under tmp_path/corpus. Files default to valid Markdown for each entry."""

    def make(
        documents: list[dict[str, Any]],
        *,
        files: dict[str, str] | None = None,
        tenants: list[dict[str, Any]] | None = None,
    ) -> Path:
        root = tmp_path / "corpus"
        root.mkdir(exist_ok=True)
        (root / "tenants.toml").write_text(_toml_tables("tenants", tenants or [TENANT]), encoding="utf-8")
        (root / "manifest.toml").write_text(_toml_tables("documents", documents), encoding="utf-8")
        files = files if files is not None else {}
        for entry in documents:
            relative = f"{entry['tenant']}/{entry['access_level']}/{entry['id']}.{entry['format']}"
            if entry["format"] == "md" and relative not in files:
                files[relative] = md_text(entry)
        for relative, text in files.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return root

    return make


@pytest.fixture
def pg_conninfo() -> Iterator[str]:
    """A fresh, migrated schema in the KC_TEST_DATABASE_URL database; dropped afterwards."""
    url = os.environ.get("KC_TEST_DATABASE_URL")
    if not url:
        if os.environ.get("CI"):
            pytest.fail("KC_TEST_DATABASE_URL is not set in CI, so the PostgreSQL tests would silently skip")
        pytest.skip("KC_TEST_DATABASE_URL is not set (make test-db)")
    schema = f"test_{uuid4().hex[:12]}"
    with psycopg.connect(url, autocommit=True) as conn:
        if not conn.info.dbname.endswith("_test"):
            pytest.fail("KC_TEST_DATABASE_URL must point to a database whose name ends in _test")
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    conninfo = make_conninfo(url, options=f"-c search_path={schema},public")  # pgvector lives in public
    try:
        apply(conninfo)
        yield conninfo
    finally:
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.db)])
def store(request: pytest.FixtureRequest) -> Iterator[Store]:
    """The same ingestion tests run against both stores."""
    if request.param == "memory":
        yield MemoryStore()
        return
    with PostgresStore(request.getfixturevalue("pg_conninfo")) as postgres:
        yield postgres
