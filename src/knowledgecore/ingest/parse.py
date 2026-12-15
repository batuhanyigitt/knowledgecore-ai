"""Page text without what every page repeats.

A Markdown file is one page. Its ``# Title`` line and the classification line with the canary are dropped:
both live in the ``documents`` table. A PDF keeps its page numbers and loses its running header and footer,
found in two ways:

* lines at the top or bottom edge of every page that differ only in their numbers ("Page 1 of 2");
* lines that a one-page PDF cannot reveal by repetition: page numbering, the canary, "<store> <title>".

The canary never reaches chunk text. Leak tests check a chunk's tenant and access rank instead, and the
canary stays on the document for the answer and MCP layers to check against.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from ..corpus import Corpus, DocFormat, Document, document_pages

EDGE_LINES = 2  # header and footer lines live in the first or last two lines of a page
PAGE_NUMBER = re.compile(r"\bPage \d+ of \d+\s*$")
CANARY = re.compile(r"KC-[0-9A-F]{10}")
DIGITS = re.compile(r"\d+")


class ParseError(ValueError):
    """A document cannot be turned into clean page text."""


@dataclass(frozen=True)
class Page:
    number: int
    text: str


def squash(text: str) -> str:
    return " ".join(text.split())


def _shape(line: str) -> str:
    """A line with its numbers blanked out, so "Page 1 of 2" and "Page 2 of 2" look the same."""
    return DIGITS.sub("#", squash(line))


def markdown_pages(text: str, doc: Document) -> list[Page]:
    kept: list[str] = []
    title_seen = False
    for line in text.splitlines():
        if not title_seen and line.strip() == f"# {doc.title}":
            title_seen = True
            continue
        if doc.canary and doc.canary in line:
            continue
        kept.append(line.rstrip())
    return [Page(1, "\n".join(kept).strip())]


def _repeated_edge_shapes(pages: list[list[str]]) -> set[str]:
    counts: Counter[str] = Counter()
    for lines in pages:
        edges = lines[:EDGE_LINES] + lines[-EDGE_LINES:]
        counts.update({_shape(line) for line in edges if line.strip()})
    return {shape for shape, count in counts.items() if count == len(pages)}


def pdf_pages(raw_pages: list[str], doc: Document, tenant_name: str) -> list[Page]:
    pages = [text.splitlines() for text in raw_pages]
    repeated = _repeated_edge_shapes(pages) if len(pages) > 1 else set()
    header = squash(f"{tenant_name} {doc.title}")
    out = []
    for number, lines in enumerate(pages, start=1):
        edge = set(range(EDGE_LINES)) | set(range(len(lines) - EDGE_LINES, len(lines)))
        kept = []
        for index, line in enumerate(lines):
            if doc.canary and doc.canary in line:
                continue
            if index in edge and (
                _shape(line) in repeated or PAGE_NUMBER.search(line) or squash(line) == header
            ):
                continue
            kept.append(line.rstrip())
        out.append(Page(number, "\n".join(kept).strip()))
    return out


def extract_pages(corpus: Corpus, doc: Document) -> list[Page]:
    """Clean text per page. Raises ParseError if a canary would survive into the text."""
    raw = document_pages(corpus, doc)
    if doc.format is DocFormat.MARKDOWN:
        pages = markdown_pages(raw[0], doc)
    else:
        pages = pdf_pages(raw, doc, corpus.tenants[doc.tenant].name)
    for page in pages:
        found = CANARY.search(page.text)
        if found:
            raise ParseError(f"{doc.id} page {page.number}: canary {found.group()} would end up in a chunk")
    return pages
