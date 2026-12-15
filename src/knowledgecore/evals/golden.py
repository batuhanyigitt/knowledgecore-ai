"""The golden set: questions, the evidence that answers them, or the reason nothing may.

Each line of ``evals/golden/v1.jsonl`` is one question asked by one principal (a tenant and a role):

* ``answerable``: the principal may read a document that answers it. ``evidence`` quotes those documents,
  ``key_facts`` are values a correct answer contains, ``reference_answer`` is a short answer in English.
* ``unauthorized``: a document of the same tenant answers it, but above the role's clearance. The expected answer
  is ``insufficient_evidence``, and ``hidden`` quotes the documents retrieval must never return for this principal.
* ``unanswerable``: nothing the principal may read answers it. ``hidden`` may quote another tenant's document that
  does, to test that tenants stay apart.

Evidence is a quote, not a chunk id. Chunk ids change with the chunker, and the chunking comparison needs one
golden set for every setting: a retrieved chunk is relevant when it comes from the evidence document and contains
the quote. The checker makes sure each quote lands in exactly one chunk with the current settings.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..corpus import Corpus, DocStatus, Document, Role, can_read
from ..ingest import Chunk, ChunkSettings, chunk_pages, extract_pages
from ..ingest.parse import CANARY, squash
from ..validate import Problem

GOLDEN_FILE = Path("evals/golden/v1.jsonl")
KINDS = ("answerable", "unauthorized", "unanswerable")
LANGUAGES = ("en", "de", "pl", "tr")
QUESTION_ID = re.compile(r"^kc-\d{3}$")
REQUIRED = ("id", "tenant", "role", "language", "question", "kind")
OPTIONAL = ("evidence", "key_facts", "reference_answer", "stale_facts", "hidden", "tags")


class GoldenError(ValueError):
    """The golden file cannot be read as questions at all."""


@dataclass(frozen=True)
class Quote:
    doc_id: str
    quote: str


@dataclass(frozen=True)
class GoldenQuestion:
    id: str
    tenant: str
    role: str
    language: str
    question: str
    kind: str
    evidence: tuple[Quote, ...] = ()
    key_facts: tuple[str, ...] = ()
    reference_answer: str = ""
    stale_facts: tuple[str, ...] = ()
    hidden: tuple[Quote, ...] = ()
    tags: tuple[str, ...] = ()

    @property
    def expected_status(self) -> str:
        return "answered" if self.kind == "answerable" else "insufficient_evidence"


def _strings(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise GoldenError(f"{where}: expected a list of strings")
    return tuple(value)


def _quotes(value: Any, where: str) -> tuple[Quote, ...]:
    if not isinstance(value, list) or not all(
        isinstance(item, dict) and set(item) == {"doc_id", "quote"} and all(isinstance(v, str) for v in item.values())
        for item in value
    ):
        raise GoldenError(f"{where}: expected a list of {{doc_id, quote}} objects")
    return tuple(Quote(item["doc_id"], item["quote"]) for item in value)


def parse_question(entry: dict[str, Any], where: str) -> GoldenQuestion:
    missing = [name for name in REQUIRED if name not in entry]
    unknown = sorted(set(entry) - set(REQUIRED) - set(OPTIONAL))
    if missing:
        raise GoldenError(f"{where}: missing {', '.join(missing)}")
    if unknown:
        raise GoldenError(f"{where}: unknown field {', '.join(unknown)}")
    for name in (*REQUIRED, "reference_answer"):
        if name in entry and not isinstance(entry[name], str):
            raise GoldenError(f"{where}: {name} must be a string")
    return GoldenQuestion(
        **{name: entry[name] for name in REQUIRED},
        evidence=_quotes(entry.get("evidence", []), f"{where} evidence"),
        key_facts=_strings(entry.get("key_facts", []), f"{where} key_facts"),
        reference_answer=entry.get("reference_answer", ""),
        stale_facts=_strings(entry.get("stale_facts", []), f"{where} stale_facts"),
        hidden=_quotes(entry.get("hidden", []), f"{where} hidden"),
        tags=_strings(entry.get("tags", []), f"{where} tags"),
    )


def load_golden(path: Path = GOLDEN_FILE) -> list[GoldenQuestion]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError as exc:
        raise GoldenError(f"{path} does not exist") from exc
    questions = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        where = f"{path.name}:{number}"
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            raise GoldenError(f"{where}: {exc.msg}") from exc
        if not isinstance(entry, dict):
            raise GoldenError(f"{where}: expected a JSON object")
        questions.append(parse_question(entry, where))
    return questions


class ChunkIndex:
    """Each document's clean text and chunks for one chunker setting, computed once."""

    def __init__(self, corpus: Corpus, settings: ChunkSettings | None = None) -> None:
        self.corpus = corpus
        self.settings = settings or ChunkSettings()
        self._chunks: dict[str, list[Chunk]] = {}
        self._text: dict[str, str] = {}

    def document(self, doc_id: str) -> Document | None:
        try:
            return self.corpus.get(doc_id)
        except KeyError:
            return None

    def _load(self, doc: Document) -> None:
        if doc.id not in self._chunks:
            pages = extract_pages(self.corpus, doc)
            self._text[doc.id] = squash("\n".join(page.text for page in pages))
            self._chunks[doc.id] = chunk_pages(doc.id, doc.format, pages, self.settings)

    def text(self, doc: Document) -> str:
        self._load(doc)
        return self._text[doc.id]

    def containing(self, doc: Document, quote: str) -> list[Chunk]:
        self._load(doc)
        needle = squash(quote)
        return [chunk for chunk in self._chunks[doc.id] if needle in squash(chunk.text)]


def _check_question(question: GoldenQuestion, index: ChunkIndex, ids: Counter[str]) -> list[Problem]:
    problems: list[Problem] = []

    def bad(message: str) -> None:
        problems.append(Problem(question.id, message))

    if not QUESTION_ID.match(question.id):
        bad("id must look like kc-001")
    if ids[question.id] > 1:
        bad("id is used by more than one question")
    if question.tenant not in index.corpus.tenants:
        bad(f"unknown tenant {question.tenant!r}")
    if question.role not in {role.value for role in Role}:
        bad(f"unknown role {question.role!r}")
    if question.language not in LANGUAGES:
        bad(f"language must be one of {', '.join(LANGUAGES)}")
    if question.kind not in KINDS:
        bad(f"kind must be one of {', '.join(KINDS)}")
    if problems:
        return problems
    if not question.question.strip():
        bad("the question is empty")
    if CANARY.search(question.question):
        bad("the question contains a canary")

    if question.kind == "answerable":
        if not question.evidence or not question.key_facts or not question.reference_answer.strip():
            bad("an answerable question needs evidence, key_facts and a reference_answer")
    elif question.evidence or question.key_facts or question.reference_answer:
        bad(f"an {question.kind} question has no evidence, key_facts or reference_answer")

    def locate(quote: Quote, label: str) -> tuple[Document | None, list[Chunk]]:
        doc = index.document(quote.doc_id)
        if doc is None:
            bad(f"{label} document {quote.doc_id} is not in the manifest")
            return None, []
        found = index.containing(doc, quote.quote)
        if not found:
            bad(f"{label} quote not found in {doc.id}: {quote.quote!r}")
        elif len(found) > 1:
            bad(f"{label} quote is in {len(found)} chunks of {doc.id}; make it more specific")
        return doc, found

    evidence_text: list[str] = []
    for quote in question.evidence:
        doc, found = locate(quote, "evidence")
        evidence_text.extend(squash(chunk.text) for chunk in found)
        if doc is None:
            continue
        if doc.tenant != question.tenant:
            bad(f"evidence {doc.id} belongs to tenant {doc.tenant}")
        elif not can_read(question.role, doc.access_level):
            bad(f"a {question.role} cannot read evidence {doc.id} ({doc.access_level.value})")
        if doc.status is not DocStatus.ACTIVE:
            bad(f"evidence {doc.id} is superseded; quote the active version")
    for fact in question.key_facts:
        if not any(squash(fact) in text for text in evidence_text):
            bad(f"key fact {fact!r} is not in the evidence chunks")

    own_tenant_hidden = False
    for quote in question.hidden:
        doc, _ = locate(quote, "hidden")
        if doc is None:
            continue
        same_tenant = doc.tenant == question.tenant
        own_tenant_hidden = own_tenant_hidden or same_tenant
        if same_tenant and can_read(question.role, doc.access_level):
            bad(f"hidden {doc.id} is readable by {question.tenant}/{question.role}, so it is not hidden")
    if question.kind == "unauthorized" and not own_tenant_hidden:
        bad("an unauthorized question needs a hidden document of its own tenant")
    if question.kind == "unanswerable" and own_tenant_hidden:
        bad("a hidden document of the same tenant makes this question unauthorized, not unanswerable")

    for fact in question.stale_facts:
        superseded = [
            doc
            for doc in index.corpus.documents
            if doc.tenant == question.tenant and doc.status is DocStatus.SUPERSEDED
        ]
        if not any(squash(fact) in index.text(doc) for doc in superseded):
            bad(f"stale fact {fact!r} is not in a superseded {question.tenant} document")
        if any(squash(fact) in text for text in evidence_text):
            bad(f"stale fact {fact!r} is also in the evidence")
    return problems


def check_golden(questions: list[GoldenQuestion], index: ChunkIndex) -> list[Problem]:
    """Every problem with the golden set against the corpus; an empty list means it is sound."""
    ids = Counter(question.id for question in questions)
    return [problem for question in questions for problem in _check_question(question, index, ids)]


def evidence_chunk_ids(question: GoldenQuestion, index: ChunkIndex, *, hidden: bool = False) -> list[str]:
    """Ids of the chunks that hold the question's evidence (or hidden) quotes with the index's chunker."""
    ids: list[str] = []
    for quote in question.hidden if hidden else question.evidence:
        doc = index.document(quote.doc_id)
        if doc is not None:
            ids.extend(chunk.id for chunk in index.containing(doc, quote.quote))
    return ids


def summary(questions: list[GoldenQuestion]) -> dict[str, Counter[str]]:
    return {
        "kind": Counter(question.kind for question in questions),
        "language": Counter(question.language for question in questions),
        "tenant": Counter(question.tenant for question in questions),
        "role": Counter(question.role for question in questions),
        "tag": Counter(tag for question in questions for tag in question.tags),
    }
