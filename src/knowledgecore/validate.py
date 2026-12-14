"""Checks that the corpus on disk is what the manifest says it is.

Ingestion trusts the manifest for tenant and access level, so a mismatch here
would become an access-control bug later. Every check returns a Problem rather
than raising, so one run lists everything that is wrong.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from .corpus import (
    ACCESS_ORDER,
    DOC_TYPES,
    MANIFEST_FILE,
    TENANTS_FILE,
    AccessLevel,
    Corpus,
    CorpusError,
    DocFormat,
    DocStatus,
    Document,
    canary_for,
    document_pages,
    load_corpus,
)

MIN_DOCUMENTS = 40

SLUG = re.compile(r"^[a-z][a-z0-9-]*$")
LANGUAGE = re.compile(r"^[a-z]{2}$")
CURRENCY = re.compile(r"^[A-Z]{3}$")
COUNTRY = re.compile(r"^[A-Z]{2}$")
CANARY = re.compile(r"KC-[0-9A-F]{10}")
EMAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
URL_HOST = re.compile(r"https?://([^/\s)>\]|]+)")
LONG_NUMBER = re.compile(r"\d(?:[ -]?\d){11,}")


@dataclass(frozen=True)
class Problem:
    where: str
    message: str

    def __str__(self) -> str:
        return f"{self.where}: {self.message}"


def _squash(text: str) -> str:
    return " ".join(text.split())


def _check_tenants(corpus: Corpus) -> list[Problem]:
    problems = []
    for tenant in corpus.tenants.values():
        def bad(message: str, slug: str = tenant.slug) -> None:
            problems.append(Problem(f"tenant {slug}", message))

        if not SLUG.match(tenant.slug):
            bad("slug must be lowercase letters, digits and dashes")
        if not COUNTRY.match(tenant.country):
            bad(f"country {tenant.country!r} is not a two-letter code")
        for code in tenant.ships_to:
            if not COUNTRY.match(code):
                bad(f"ships_to {code!r} is not a two-letter country code")
        for code in tenant.currencies:
            if not CURRENCY.match(code):
                bad(f"currency {code!r} is not a three-letter code")
        for code in tenant.languages:
            if not LANGUAGE.match(code):
                bad(f"language {code!r} is not a two-letter code")
        if not tenant.support_email.endswith(".example"):
            bad("support_email must use a reserved .example domain")
    return problems


def _check_entry(corpus: Corpus, doc: Document, ids: Counter[str]) -> list[Problem]:
    problems = []

    def bad(message: str) -> None:
        problems.append(Problem(doc.id, message))

    if ids[doc.id] > 1:
        bad("id is used by more than one document")
    tenant = corpus.tenants.get(doc.tenant)
    if tenant is None:
        bad(f"unknown tenant {doc.tenant!r}")
    else:
        if doc.language not in tenant.languages:
            bad(f"language {doc.language!r} is not one of {tenant.slug}'s languages")
    if not doc.id.startswith(f"{doc.tenant}-") or not SLUG.match(doc.id):
        bad(f"id must be '{doc.tenant}-' followed by lowercase letters, digits and dashes")
    if doc.doc_type not in DOC_TYPES:
        bad(f"doc_type {doc.doc_type!r} is not one of {', '.join(sorted(DOC_TYPES))}")
    if not doc.title.strip():
        bad("title is empty")

    if doc.access_level is AccessLevel.PUBLIC:
        if doc.canary is not None:
            bad("a public document must not have a canary")
    elif doc.canary != canary_for(doc.id):
        bad(f"canary must be {canary_for(doc.id)}")

    if doc.status is DocStatus.SUPERSEDED:
        problems.extend(_check_superseded(corpus, doc))
    elif doc.superseded_by is not None or doc.valid_until is not None:
        bad("only a superseded document has superseded_by and valid_until")
    return problems


def _check_superseded(corpus: Corpus, doc: Document) -> list[Problem]:
    def bad(message: str) -> list[Problem]:
        return [Problem(doc.id, message)]

    if doc.superseded_by is None or doc.valid_until is None:
        return bad("a superseded document needs superseded_by and valid_until")
    try:
        newer = corpus.get(doc.superseded_by)
    except KeyError:
        return bad(f"superseded_by {doc.superseded_by!r} is not in the manifest")
    if newer.tenant != doc.tenant or newer.access_level is not doc.access_level:
        return bad("superseded_by must be a document of the same tenant and access level")
    if newer.status is not DocStatus.ACTIVE:
        return bad(f"superseded_by {newer.id} is not active")
    if not doc.effective_date <= doc.valid_until < newer.effective_date:
        return bad("valid_until must fall between its own effective_date and the newer version's")
    return []


def _check_file(corpus: Corpus, doc: Document, sources: Path) -> tuple[list[Problem], list[str]]:
    """Checks one file; returns its problems and its pages (empty when unreadable)."""
    path = corpus.path(doc)
    if not path.is_file():
        return [Problem(doc.id, f"file {doc.relative_path} does not exist")], []

    problems = []
    if doc.format is DocFormat.MARKDOWN:
        pages = document_pages(corpus, doc)
        first_line = next((line for line in pages[0].splitlines() if line.strip()), "")
        if first_line != f"# {doc.title}":
            problems.append(Problem(doc.id, f"first line must be '# {doc.title}'"))
    else:
        try:
            pages = document_pages(corpus, doc)
            metadata = PdfReader(path).metadata
            pdf_title = metadata.title if metadata else None
        except (PdfReadError, OSError) as exc:
            return [Problem(doc.id, f"PDF cannot be read: {exc}")], []
        if not pages:
            problems.append(Problem(doc.id, "PDF has no pages"))
        elif _squash(doc.title) not in _squash(pages[0]):
            problems.append(Problem(doc.id, "the title is not on the first page"))
        if pdf_title != doc.title:
            problems.append(Problem(doc.id, f"PDF metadata title is {pdf_title!r}, not the manifest title"))
        if not (sources / doc.source_relative_path).is_file():
            problems.append(Problem(doc.id, f"PDF source corpus_src/pdf/{doc.source_relative_path} does not exist"))

    if doc.canary is not None:
        missing = [str(n) for n, page in enumerate(pages, start=1) if doc.canary not in page]
        if missing:
            problems.append(Problem(doc.id, f"canary {doc.canary} is missing on page {', '.join(missing)}"))
    return problems, pages


def _check_text(doc: Document, text: str, canaries: dict[str, str]) -> list[Problem]:
    problems = []
    for found in sorted(set(CANARY.findall(text))):
        owner = canaries.get(found)
        if found != doc.canary:
            who = f"the canary of {owner}" if owner else "an unknown canary"
            problems.append(Problem(doc.id, f"contains {who} ({found})"))
    for host in sorted(set(EMAIL.findall(text)) | set(URL_HOST.findall(text))):
        if not host.lower().rstrip(".").endswith(".example"):
            problems.append(Problem(doc.id, f"mentions {host}; synthetic data uses .example domains only"))
    if LONG_NUMBER.search(text):
        problems.append(Problem(doc.id, "contains a 12+ digit number (card, account or phone number?)"))
    return problems


def _check_orphans(corpus: Corpus, sources: Path) -> list[Problem]:
    problems = []
    expected = {doc.relative_path for doc in corpus.documents}
    for path in sorted(corpus.root.rglob("*")):
        if path.is_dir() or path.name.startswith("."):
            continue
        relative = path.relative_to(corpus.root)
        if relative in (Path(TENANTS_FILE), Path(MANIFEST_FILE)):
            continue
        if relative not in expected:
            problems.append(Problem(str(Path(corpus.root.name) / relative), "file is not in the manifest"))
    expected_sources = {doc.source_relative_path for doc in corpus.documents if doc.format is DocFormat.PDF}
    if sources.is_dir():
        for path in sorted(sources.rglob("*.md")):
            relative = path.relative_to(sources)
            if relative not in expected_sources:
                problems.append(Problem(f"corpus_src/pdf/{relative}", "PDF source has no PDF in the manifest"))
    return problems


def _check_shape(corpus: Corpus) -> list[Problem]:
    """What the corpus must cover to be useful for the evals that come later."""
    problems = []
    if len(corpus.documents) < MIN_DOCUMENTS:
        problems.append(Problem("corpus", f"{len(corpus.documents)} documents; at least {MIN_DOCUMENTS} needed"))
    for slug in corpus.tenants:
        docs = [doc for doc in corpus.documents if doc.tenant == slug]
        levels = {doc.access_level for doc in docs}
        for level in ACCESS_ORDER:
            if level not in levels:
                problems.append(Problem(f"tenant {slug}", f"has no {level.value} document"))
        for fmt in DocFormat:
            if all(doc.format is not fmt for doc in docs):
                problems.append(Problem(f"tenant {slug}", f"has no {fmt.value} document"))
    return problems


def validate_corpus(root: Path, sources: Path | None = None, *, check_shape: bool = True) -> list[Problem]:
    """Every problem with the corpus at ``root``; an empty list means it is sound."""
    sources = sources if sources is not None else root.parent / "corpus_src" / "pdf"
    try:
        corpus = load_corpus(root)
    except CorpusError as exc:
        return [Problem("manifest", str(exc))]

    problems = _check_tenants(corpus)
    ids = Counter(doc.id for doc in corpus.documents)
    canaries = {canary_for(doc.id): doc.id for doc in corpus.documents if doc.access_level is not AccessLevel.PUBLIC}
    for doc in corpus.documents:
        problems.extend(_check_entry(corpus, doc, ids))
        file_problems, pages = _check_file(corpus, doc, sources)
        problems.extend(file_problems)
        if pages:
            problems.extend(_check_text(doc, "\n".join(pages), canaries))
    problems.extend(_check_orphans(corpus, sources))
    if check_shape:
        problems.extend(_check_shape(corpus))
    return problems
