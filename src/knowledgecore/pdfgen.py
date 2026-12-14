"""Builds the corpus PDFs from their sources in corpus_src/pdf.

Product manuals and supplier spec sheets arrive as PDFs in real stores, so the
corpus has PDFs too: several pages, tables, and a header and footer repeated on
every page, which ingestion has to cope with. The sources use a small Markdown
subset (see docs/corpus.md) so the PDFs can be edited and rebuilt.

Needs the ``corpus`` extra (reportlab). The build is deterministic: the same
source gives the same text, page for page.
"""

from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Any

from pypdf import PdfReader
from reportlab import rl_config
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    Flowable,
    KeepTogether,
    ListFlowable,
    ListItem,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .corpus import AccessLevel, Corpus, DocFormat, Document

FONTS_DIR = Path(__file__).resolve().parents[2] / "corpus_src" / "fonts"
FONT = "KCSans"
FONT_BOLD = "KCSans-Bold"
PAGE_BREAK = "<<<pagebreak>>>"
MARGIN = 20 * mm

INK = colors.HexColor("#1f2328")
MUTED = colors.HexColor("#59636e")
RULE = colors.HexColor("#d1d9e0")
SHADE = colors.HexColor("#f6f8fa")
CALLOUT = colors.HexColor("#fff8e5")
CALLOUT_EDGE = colors.HexColor("#d4a72c")


def _register_fonts(fonts_dir: Path = FONTS_DIR) -> None:
    if FONT in pdfmetrics.getRegisteredFontNames():
        return
    pdfmetrics.registerFont(TTFont(FONT, str(fonts_dir / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont(FONT_BOLD, str(fonts_dir / "DejaVuSans-Bold.ttf")))
    pdfmetrics.registerFontFamily(FONT, normal=FONT, bold=FONT_BOLD, italic=FONT, boldItalic=FONT_BOLD)


def _style(name: str, **kwargs: Any) -> ParagraphStyle:
    base: dict[str, Any] = {"fontName": FONT, "fontSize": 9.5, "leading": 13.5, "textColor": INK, "alignment": TA_LEFT}
    return ParagraphStyle(name, **{**base, **kwargs})


STYLES = {
    "title": _style("title", fontName=FONT_BOLD, fontSize=17, leading=21, spaceAfter=10),
    "h2": _style("h2", fontName=FONT_BOLD, fontSize=12, leading=15, spaceBefore=10, spaceAfter=4),
    "h3": _style("h3", fontName=FONT_BOLD, fontSize=10.5, leading=13.5, spaceBefore=7, spaceAfter=3),
    "body": _style("body", spaceAfter=5),
    "cell": _style("cell", fontSize=8.5, leading=11),
    "cell_head": _style("cell_head", fontName=FONT_BOLD, fontSize=8.5, leading=11),
    "callout": _style("callout", fontSize=9, leading=12.5),
}


def _inline(text: str) -> str:
    """Escapes text for reportlab's paragraph markup and turns **bold** into <b>."""
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escape(text, quote=False))


@dataclass(frozen=True)
class Block:
    kind: str  # title, h2, h3, paragraph, bullets, numbers, table, callout, pagebreak
    lines: tuple[str, ...]


def parse_source(text: str) -> list[Block]:
    """Splits a source into blocks. Consecutive lines of the same kind form one block."""
    blocks: list[Block] = []
    kind: str | None = None
    lines: list[str] = []

    def flush() -> None:
        nonlocal kind, lines
        if kind is not None:
            blocks.append(Block(kind, tuple(lines)))
        kind, lines = None, []

    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            flush()
            continue
        if line.strip() == PAGE_BREAK:
            flush()
            blocks.append(Block("pagebreak", ()))
            continue
        heading = re.match(r"^(#{1,3}) (.+)$", line)
        if heading:
            flush()
            level = len(heading.group(1))
            blocks.append(Block({1: "title", 2: "h2", 3: "h3"}[level], (heading.group(2).strip(),)))
            continue
        if line.startswith("- "):
            this, content = "bullets", line[2:]
        elif re.match(r"^\d+\. ", line):
            this, content = "numbers", line.split(". ", 1)[1]
        elif line.startswith("|"):
            this, content = "table", line
        elif line.startswith("> "):
            this, content = "callout", line[2:]
        else:
            this, content = "paragraph", line.strip()
        if this != kind:
            flush()
            kind = this
        lines.append(content)
    flush()
    if not blocks or blocks[0].kind != "title":
        raise ValueError("a PDF source must start with a '# Title' line")
    return blocks


def _table(lines: tuple[str, ...], width: float) -> Table:
    rows = [[cell.strip() for cell in line.strip().strip("|").split("|")] for line in lines]
    has_header = len(rows) > 1 and all(re.fullmatch(r":?-{3,}:?", cell) for cell in rows[1])
    if has_header:
        rows = [rows[0], *rows[2:]]
    columns = max(len(row) for row in rows)
    rows = [row + [""] * (columns - len(row)) for row in rows]
    lengths = [max(len(row[i]) for row in rows) + 4 for i in range(columns)]
    shares = [max(length / sum(lengths), 0.12) for length in lengths]
    widths = [width * share / sum(shares) for share in shares]
    data = [
        [Paragraph(_inline(cell), STYLES["cell_head" if has_header and r == 0 else "cell"]) for cell in row]
        for r, row in enumerate(rows)
    ]
    style = [
        ("GRID", (0, 0), (-1, -1), 0.4, RULE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    if has_header:
        style.append(("BACKGROUND", (0, 0), (-1, 0), SHADE))
    table = Table(data, colWidths=widths, repeatRows=1 if has_header else 0, hAlign="LEFT")
    table.setStyle(TableStyle(style))
    return table


def _flowables(blocks: list[Block], width: float) -> list[Flowable]:
    story: list[Flowable] = []
    pending_heading: Flowable | None = None

    def add(flowable: Flowable) -> None:
        nonlocal pending_heading
        if pending_heading is not None:  # keep a heading on the same page as what follows it
            story.append(KeepTogether([pending_heading, flowable]))
            pending_heading = None
        else:
            story.append(flowable)

    for block in blocks:
        if block.kind == "title":
            story.append(Paragraph(_inline(block.lines[0]), STYLES["title"]))
        elif block.kind in ("h2", "h3"):
            if pending_heading is not None:
                story.append(pending_heading)
            pending_heading = Paragraph(_inline(block.lines[0]), STYLES[block.kind])
        elif block.kind == "paragraph":
            add(Paragraph(_inline(" ".join(block.lines)), STYLES["body"]))
        elif block.kind in ("bullets", "numbers"):
            items = [ListItem(Paragraph(_inline(line), STYLES["body"]), leftIndent=14) for line in block.lines]
            kwargs: dict[str, Any] = {"bulletFontName": FONT, "bulletFontSize": 9, "leftIndent": 14}
            if block.kind == "bullets":
                add(ListFlowable(items, bulletType="bullet", start="•", **kwargs))
            else:
                add(ListFlowable(items, bulletType="1", **kwargs))
        elif block.kind == "table":
            add(_table(block.lines, width))
            story.append(Spacer(1, 6))
        elif block.kind == "callout":
            box = Table([[Paragraph(_inline(" ".join(block.lines)), STYLES["callout"])]], colWidths=[width])
            box.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, -1), CALLOUT),
                        ("LINEBEFORE", (0, 0), (0, -1), 2.5, CALLOUT_EDGE),
                        ("LEFTPADDING", (0, 0), (-1, -1), 8),
                        ("TOPPADDING", (0, 0), (-1, -1), 5),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                    ]
                )
            )
            add(box)
            story.append(Spacer(1, 6))
        elif block.kind == "pagebreak":
            if pending_heading is not None:
                story.append(pending_heading)
                pending_heading = None
            story.append(PageBreak())
    if pending_heading is not None:
        story.append(pending_heading)
    return story


def classification_label(doc: Document) -> str:
    if doc.access_level is AccessLevel.PUBLIC:
        return "Public"
    audience = "Support agents only" if doc.access_level is AccessLevel.SUPPORT_AGENT else "Internal"
    return f"{audience} · Ref {doc.canary}"


def _canvas_class(header_left: str, header_right: str, footer_left: str) -> type[canvas.Canvas]:
    class FurnishedCanvas(canvas.Canvas):
        """Draws the header and a 'Page x of y' footer once the page count is known."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._pages: list[dict[str, Any]] = []

        def showPage(self) -> None:  # noqa: N802 - reportlab's name
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self) -> None:
            total = len(self._pages)
            for number, state in enumerate(self._pages, start=1):
                self.__dict__.update(state)
                self._furnish(number, total)
                super().showPage()
            super().save()

        def _furnish(self, number: int, total: int) -> None:
            width, height = A4
            self.setFont(FONT, 7.5)
            self.setFillColor(MUTED)
            self.drawString(MARGIN, height - 12 * mm, header_left)
            self.drawRightString(width - MARGIN, height - 12 * mm, header_right)
            self.setStrokeColor(RULE)
            self.setLineWidth(0.5)
            self.line(MARGIN, height - 13.5 * mm, width - MARGIN, height - 13.5 * mm)
            self.line(MARGIN, 13.5 * mm, width - MARGIN, 13.5 * mm)
            self.drawString(MARGIN, 10 * mm, footer_left)
            self.drawRightString(width - MARGIN, 10 * mm, f"Page {number} of {total}")

    return FurnishedCanvas


def build_pdf(source: str, out: Path, *, doc: Document, tenant_name: str, fonts_dir: Path = FONTS_DIR) -> None:
    _register_fonts(fonts_dir)
    rl_config.invariant = 1  # fixed dates and ids, so a rebuild gives the same file
    blocks = parse_source(source)
    title = blocks[0].lines[0]
    out.parent.mkdir(parents=True, exist_ok=True)
    template = SimpleDocTemplate(
        str(out),
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN + 2 * mm,
        bottomMargin=MARGIN,
        title=title,
        author=tenant_name,
        subject=doc.id,
        creator="KnowledgeCore synthetic corpus",
        keywords=f"tenant:{doc.tenant}, access:{doc.access_level.value}, lang:{doc.language}",
        invariant=1,
    )
    template.build(
        _flowables(blocks, template.width),
        canvasmaker=_canvas_class(tenant_name, title, classification_label(doc)),
    )


def build_corpus_pdfs(corpus: Corpus, sources: Path, out_root: Path | None = None) -> list[Path]:
    """Builds every PDF in the manifest; returns the paths written."""
    out_root = out_root if out_root is not None else corpus.root
    written = []
    for doc in corpus.documents:
        if doc.format is not DocFormat.PDF:
            continue
        out = out_root / doc.relative_path
        source = (sources / doc.source_relative_path).read_text(encoding="utf-8")
        build_pdf(source, out, doc=doc, tenant_name=corpus.tenants[doc.tenant].name)
        written.append(out)
    return written


def _page_texts(path: Path) -> list[str]:
    return [" ".join((page.extract_text() or "").split()) for page in PdfReader(path).pages]


def stale_pdfs(corpus: Corpus, sources: Path) -> list[str]:
    """Ids of PDFs whose text no longer matches what their source builds to."""
    stale = []
    with tempfile.TemporaryDirectory() as tmp:
        build_corpus_pdfs(corpus, sources, Path(tmp))
        for doc in corpus.documents:
            if doc.format is not DocFormat.PDF:
                continue
            committed = corpus.path(doc)
            if not committed.is_file() or _page_texts(committed) != _page_texts(Path(tmp) / doc.relative_path):
                stale.append(doc.id)
    return stale
