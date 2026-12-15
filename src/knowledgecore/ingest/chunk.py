"""Clean pages into chunks: contiguous passages of a few hundred words that never cross a page.

Markdown is split at ``##`` to ``######`` headings, so a chunk is usually one section and knows its heading
path. A section longer than ``max_chars`` is split at blank lines (paragraphs, lists, tables), a block that is
still too long at line ends, and a line at spaces, into pieces of about equal size. PDF text has no reliable
headings, so a PDF page is split the same way without them. A piece shorter than ``min_chars`` joins its
neighbour when the two fit together.

Chunks are excerpts: joined in order, a page's chunks give back the page text, whitespace aside. Ids are
``<doc_id>#p<page>-c<n>``, so the same text and settings always give the same ids.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass

from ..corpus import DocFormat
from .parse import Page

HEADING = re.compile(r"^(#{2,6})\s+(.+?)\s*#*\s*$")
# Where an oversized text may be cut, coarsest first, and how its pieces are joined again.
CUTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\n\s*\n"), "\n\n"),
    (re.compile(r"\n"), "\n"),
    (re.compile(r" +"), " "),
)


@dataclass(frozen=True)
class ChunkSettings:
    max_chars: int = 1200
    min_chars: int = 200

    def __post_init__(self) -> None:
        if not 0 < self.min_chars < self.max_chars:
            raise ValueError("need 0 < min_chars < max_chars")

    @property
    def name(self) -> str:
        """Stored with every document: a different chunker means the document is chunked again."""
        return f"sections-v1/max{self.max_chars}/min{self.min_chars}"


@dataclass(frozen=True)
class Chunk:
    id: str
    page: int
    ordinal: int
    heading: str
    text: str

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()


def sections(text: str) -> list[tuple[str, str]]:
    """(heading path, text) per Markdown section; the text starts with its own heading line."""
    out: list[tuple[str, str]] = []
    path: list[tuple[int, str]] = []
    heading = ""
    lines: list[str] = []

    def flush() -> None:
        body = "\n".join(lines).strip()
        if body:
            out.append((heading, body))

    for line in text.splitlines():
        match = HEADING.match(line)
        if match:
            flush()
            level = len(match.group(1))
            path = [(lvl, name) for lvl, name in path if lvl < level] + [(level, match.group(2))]
            heading = " > ".join(name for _, name in path)
            lines = [line]
        else:
            lines.append(line)
    flush()
    return out


def _pack(units: list[str], joiner: str, max_chars: int) -> list[str]:
    """Consecutive units joined into as few pieces as fit, each as close as it can get to an equal share."""
    pieces: list[str] = []
    rest = list(units)
    while rest:
        size = len(joiner.join(rest))
        target = size / math.ceil(size / max_chars)
        current = [rest.pop(0)]
        while rest:
            longer = joiner.join([*current, rest[0]])
            if len(longer) > max_chars or abs(len(longer) - target) > abs(len(joiner.join(current)) - target):
                break
            current.append(rest.pop(0))
        pieces.append(joiner.join(current))
    return pieces


def _cut(text: str) -> tuple[list[str], str] | None:
    for pattern, joiner in CUTS:
        units = [unit.strip("\n") for unit in pattern.split(text) if unit.strip()]
        if len(units) > 1:
            return units, joiner
    return None


def split_text(text: str, max_chars: int) -> list[str]:
    """Pieces of at most max_chars, cut at the coarsest boundary that works."""
    if len(text) <= max_chars:
        return [text]
    cut = _cut(text)
    if cut is None:  # one very long word
        return [text[start : start + max_chars] for start in range(0, len(text), max_chars)]
    units, joiner = cut
    pieces: list[str] = []
    run: list[str] = []
    for unit in units:
        if len(unit) > max_chars:
            pieces.extend(_pack(run, joiner, max_chars))
            run = []
            pieces.extend(split_text(unit, max_chars))
        else:
            run.append(unit)
    pieces.extend(_pack(run, joiner, max_chars))
    return pieces


def _join_headings(first: str, second: str) -> str:
    if not first or first == second:
        return second
    if not second:
        return first
    return f"{first} / {second}"


def _merge_small(pieces: list[tuple[str, str]], settings: ChunkSettings) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for heading, text in pieces:
        if out:
            last_heading, last_text = out[-1]
            joined = f"{last_text}\n\n{text}"
            small = min(len(last_text), len(text)) < settings.min_chars
            if small and len(joined) <= settings.max_chars:
                out[-1] = (_join_headings(last_heading, heading), joined)
                continue
        out.append((heading, text))
    return out


def chunk_pages(doc_id: str, fmt: DocFormat, pages: list[Page], settings: ChunkSettings) -> list[Chunk]:
    chunks = []
    for page in pages:
        if not page.text.strip():
            continue
        parts = sections(page.text) if fmt is DocFormat.MARKDOWN else [("", page.text)]
        pieces = [(heading, piece) for heading, text in parts for piece in split_text(text, settings.max_chars)]
        for ordinal, (heading, text) in enumerate(_merge_small(pieces, settings), start=1):
            chunks.append(Chunk(f"{doc_id}#p{page.number}-c{ordinal}", page.number, ordinal, heading, text))
    return chunks
