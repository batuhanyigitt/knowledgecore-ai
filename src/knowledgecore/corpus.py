"""The synthetic corpus: tenants, documents, and who may read them.

Everything about a document (tenant, access level, version, status) comes from
``corpus/manifest.toml``. The file itself lives at
``corpus/<tenant>/<access_level>/<id>.<format>``; the validator checks that the
two agree, so ingestion can trust the manifest.
"""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any

from pypdf import PdfReader

LANGUAGES = ("en", "de", "pl", "tr")
TENANTS_FILE = "tenants.toml"
MANIFEST_FILE = "manifest.toml"


class AccessLevel(StrEnum):
    """How sensitive a document is. Ordered: each level can read the ones before it."""

    PUBLIC = "public"
    SUPPORT_AGENT = "support_agent"
    INTERNAL = "internal"


ACCESS_ORDER: tuple[AccessLevel, ...] = (AccessLevel.PUBLIC, AccessLevel.SUPPORT_AGENT, AccessLevel.INTERNAL)


class Role(StrEnum):
    """Who is asking. A role is always scoped to one tenant."""

    CUSTOMER = "customer"
    SUPPORT_AGENT = "support_agent"
    STAFF = "staff"


CLEARANCE: dict[Role, AccessLevel] = {
    Role.CUSTOMER: AccessLevel.PUBLIC,
    Role.SUPPORT_AGENT: AccessLevel.SUPPORT_AGENT,
    Role.STAFF: AccessLevel.INTERNAL,
}


def readable_levels(role: Role | str) -> frozenset[AccessLevel]:
    """The access levels a role may read. Raises ValueError for an unknown role."""
    ceiling = ACCESS_ORDER.index(CLEARANCE[Role(role)])
    return frozenset(ACCESS_ORDER[: ceiling + 1])


def can_read(role: Role | str, level: AccessLevel | str) -> bool:
    return AccessLevel(level) in readable_levels(role)


class DocFormat(StrEnum):
    MARKDOWN = "md"
    PDF = "pdf"


class DocStatus(StrEnum):
    ACTIVE = "active"
    SUPERSEDED = "superseded"


DOC_TYPES = frozenset({"policy", "faq", "manual", "guide", "playbook", "procedure", "supplier_spec", "reference"})


def canary_for(doc_id: str) -> str:
    """The marker every non-public document carries, so a leak shows up as a plain string match."""
    digest = hashlib.sha256(f"knowledgecore-canary:{doc_id}".encode()).hexdigest()
    return f"KC-{digest[:10].upper()}"


class CorpusError(ValueError):
    """The tenants file or the manifest cannot be read as a corpus at all."""


@dataclass(frozen=True)
class Tenant:
    slug: str
    name: str
    country: str
    city: str
    timezone: str
    currencies: tuple[str, ...]
    ships_to: tuple[str, ...]
    languages: tuple[str, ...]
    categories: tuple[str, ...]
    support_email: str
    note: str = ""


@dataclass(frozen=True)
class Document:
    id: str
    tenant: str
    access_level: AccessLevel
    format: DocFormat
    title: str
    doc_type: str
    language: str
    version: str
    effective_date: date
    status: DocStatus = DocStatus.ACTIVE
    superseded_by: str | None = None
    valid_until: date | None = None
    canary: str | None = None

    @property
    def relative_path(self) -> Path:
        return Path(self.tenant) / self.access_level.value / f"{self.id}.{self.format.value}"

    @property
    def source_relative_path(self) -> Path:
        """Where a PDF's source lives under corpus_src/pdf."""
        return Path(self.tenant) / f"{self.id}.md"


@dataclass(frozen=True)
class Corpus:
    root: Path
    tenants: dict[str, Tenant]
    documents: tuple[Document, ...]

    def path(self, doc: Document) -> Path:
        return self.root / doc.relative_path

    def get(self, doc_id: str) -> Document:
        for doc in self.documents:
            if doc.id == doc_id:
                return doc
        raise KeyError(doc_id)


_TENANT_FIELDS = {f for f in Tenant.__dataclass_fields__}
_TENANT_REQUIRED = _TENANT_FIELDS - {"note"}
_DOC_FIELDS = {f for f in Document.__dataclass_fields__}
_DOC_REQUIRED = {"id", "tenant", "access_level", "format", "title", "doc_type", "language", "version", "effective_date"}


def _check_keys(entry: dict[str, Any], *, allowed: set[str], required: set[str], where: str) -> None:
    missing = sorted(required - entry.keys())
    unknown = sorted(entry.keys() - allowed)
    if missing:
        raise CorpusError(f"{where}: missing {', '.join(missing)}")
    if unknown:
        raise CorpusError(f"{where}: unknown field {', '.join(unknown)}")


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except FileNotFoundError as exc:
        raise CorpusError(f"{path} does not exist") from exc
    except tomllib.TOMLDecodeError as exc:
        raise CorpusError(f"{path}: {exc}") from exc


def _parse_tenant(entry: dict[str, Any], index: int) -> Tenant:
    where = f"tenants[{index}] ({entry.get('slug', '?')})"
    _check_keys(entry, allowed=_TENANT_FIELDS, required=_TENANT_REQUIRED, where=where)
    tuple_fields = {"currencies", "ships_to", "languages", "categories"}
    values: dict[str, Any] = {key: tuple(value) if key in tuple_fields else value for key, value in entry.items()}
    return Tenant(**values)


def _parse_document(entry: dict[str, Any], index: int) -> Document:
    where = f"documents[{index}] ({entry.get('id', '?')})"
    _check_keys(entry, allowed=_DOC_FIELDS, required=_DOC_REQUIRED, where=where)
    for key in ("effective_date", "valid_until"):
        if key in entry and not isinstance(entry[key], date):
            raise CorpusError(f"{where}: {key} must be a TOML date like 2026-01-01")
    try:
        return Document(
            **{
                **entry,
                "access_level": AccessLevel(entry["access_level"]),
                "format": DocFormat(entry["format"]),
                "status": DocStatus(entry.get("status", DocStatus.ACTIVE)),
            }
        )
    except ValueError as exc:
        raise CorpusError(f"{where}: {exc}") from exc


def load_corpus(root: Path) -> Corpus:
    tenants_data = _read_toml(root / TENANTS_FILE)
    manifest = _read_toml(root / MANIFEST_FILE)
    tenants = [_parse_tenant(entry, i) for i, entry in enumerate(tenants_data.get("tenants", []))]
    documents = tuple(_parse_document(entry, i) for i, entry in enumerate(manifest.get("documents", [])))
    by_slug: dict[str, Tenant] = {}
    for tenant in tenants:
        if tenant.slug in by_slug:
            raise CorpusError(f"tenant {tenant.slug} is listed twice")
        by_slug[tenant.slug] = tenant
    return Corpus(root=root, tenants=by_slug, documents=documents)


def document_pages(corpus: Corpus, doc: Document) -> list[str]:
    """The document's text, one string per page. A Markdown file is one page."""
    path = corpus.path(doc)
    if doc.format is DocFormat.MARKDOWN:
        return [path.read_text(encoding="utf-8")]
    return [page.extract_text() or "" for page in PdfReader(path).pages]
