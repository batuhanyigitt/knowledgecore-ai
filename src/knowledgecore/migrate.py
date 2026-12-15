"""A small migration runner: numbered .sql files in ``migrations/``, applied once, in order.

Plain SQL keeps the constraints, foreign keys and (later) row-level security policies visible exactly as
PostgreSQL runs them. Applied versions are recorded in ``schema_migrations``. Pending files run in one
transaction under an advisory lock, so a broken migration leaves the database as it was.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import psycopg

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"
FILENAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
LOCK_KEY = "knowledgecore:migrate"


@dataclass(frozen=True)
class Migration:
    version: str
    path: Path


def discover(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    """Migrations sorted by version; badly named files and duplicate numbers are errors."""
    found: dict[str, Migration] = {}
    for path in sorted(directory.glob("*.sql")):
        match = FILENAME.match(path.name)
        if not match:
            raise ValueError(f"bad migration filename {path.name}: expected 0001_name.sql")
        version = match.group(1)
        if version in found:
            raise ValueError(f"migration number {version} is used twice")
        found[version] = Migration(version, path)
    return [found[version] for version in sorted(found)]


def apply(conninfo: str, directory: Path = MIGRATIONS_DIR) -> list[str]:
    """Applies pending migrations and returns their versions. Safe to run concurrently."""
    applied_now: list[str] = []
    with psycopg.connect(conninfo, autocommit=True) as conn, conn.transaction():
        # Two deploys starting at once must not both apply the same file.
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (LOCK_KEY,))
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
        applied = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
        for migration in discover(directory):
            if migration.version in applied:
                continue
            conn.execute(migration.path.read_text(encoding="utf-8").encode())  # several statements: no params
            conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (migration.version,))
            applied_now.append(migration.version)
    return applied_now
