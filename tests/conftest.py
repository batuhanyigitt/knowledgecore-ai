from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from knowledgecore.corpus import canary_for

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
