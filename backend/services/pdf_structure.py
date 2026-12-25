"""Text geometry independent of the lifetime of the PyMuPDF document."""
from dataclasses import dataclass, field

import fitz

from .markers import LABEL, next_marker, superscript

Box = tuple[float, float, float, float]
Source = tuple[int, int]  # 1-based page number, 0-based block index


@dataclass
class Paragraph:
    text: str
    sources: list[Source]


@dataclass(frozen=True)
class PDFLine:
    text: str
    bbox: Box
    font_name: str
    font_size: float
    is_bold: bool
    page_number: int
    monospace: bool = False


@dataclass
class PDFBlock:
    lines: list[PDFLine]
    kind: str = "body"
    table_bounds: Box | None = None
    cells: list[list[str]] | None = None
    table_spans: dict[str, tuple[int, int]] = field(default_factory=dict)
    estimated_grid: bool = False
    clean_text: str = field(init=False)

    def __post_init__(self):
        self.clean_text = self.raw_text

    @property
    def raw_text(self):
        return "\n".join(line.text for line in self.lines)

    @property
    def bbox(self) -> Box:
        x0, y0, x1, y1 = zip(*(line.bbox for line in self.lines))
        return min(x0), min(y0), max(x1), max(y1)


@dataclass
class PDFPage:
    page_number: int
    width: float
    height: float
    blocks: list[PDFBlock]
    raw_text: str
    continues_from_previous: Source | None = None
    continues_to_next: Source | None = None
    rotation: int = 0

    def line_boxes(self, block_index):
        """Normalized line edges in the rendered (rotated) page."""
        def point(x, y):
            x = min(1, max(0, x / self.width))
            y = min(1, max(0, y / self.height))
            if self.rotation == 90:
                return 1 - y, x
            if self.rotation == 180:
                return 1 - x, 1 - y
            if self.rotation == 270:
                return y, 1 - x
            return x, y

        block = self.blocks[block_index]
        boxes = [block.table_bounds] if block.table_bounds else (line.bbox for line in block.lines)
        for left, top, right, bottom in boxes:
            x, y = point(left, top)
            u, v = point(right, bottom)
            if x != u and y != v:
                yield [min(x, u), min(y, v), max(x, u), max(y, v)]

    @property
    def visible_indices(self):
        return [i for i, block in enumerate(self.blocks) if block.clean_text]

    @property
    def has_text(self):
        return bool(self.raw_text.strip())

    @property
    def clean_text(self):
        return "\n\n".join(b.clean_text for b in self.blocks if b.clean_text)


# How far above the baseline of its text a note label sits, as a share of the text size.
RAISED = .12
CLEARLY_RAISED = .25


def visible(span):
    return [c for c in span["chars"] if not c["c"].isspace()]


def baseline(span):
    """Where the visible characters stand. The box of a run also depends on its font."""
    return visible(span)[0]["origin"][1]


def _gap_before(spans, i):
    """Blank distance left of a run. Its own box can contain the space around it."""
    left = min(c["bbox"][0] for c in visible(spans[i]))
    before = [c["bbox"][2] for span in spans[:i] for c in visible(span)]
    return left - max(before) if before else 0


def _line_text(spans, main, characters):
    """Join the runs of a line, writing small raised note labels as superscripts.

    `characters` returns the same runs with a position for every character. Only a line
    that can hold a label needs it.
    """
    text = ""
    for i, span in enumerate(spans):
        part = span["text"]
        label = part.strip()
        following = "".join(s["text"] for s in spans[i + 1:]).lstrip()
        size = main["size"]
        lift = 0
        if span is not main and LABEL.fullmatch(label) and span["size"] <= 1.05 * size:
            detailed = characters()
            lift = baseline(detailed[spans.index(main)]) - baseline(detailed[i])
        # The note itself can open with a label as large as its small text.
        small = span["size"] <= .9 * size and lift >= RAISED * size
        opening = not text.strip() and lift >= CLEARLY_RAISED * size
        if (small or opening) and not following.startswith(("/", "⁄")):
            mark = superscript(label)
            if text.strip():
                gap = _gap_before(detailed, i)
                # After a real space the label belongs to the next word, as in the ¹⁴C.
                before = text.rstrip()
                if gap > .2 * size:
                    before += " "
                else:
                    before += next_marker(before, gap, size)
                text = before + mark + part[len(part.rstrip()):]
            else:
                text += mark + ("" if following and not following[0].isalnum() else " ")
        else:
            text += part
    return text


def extract(page: fitz.Page) -> PDFPage:
    flags = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
    text_page = page.get_textpage(flags=flags)
    data = text_page.extractDICT()
    number = page.number + 1
    blocks = []
    raw = []

    def characters(b, r):
        if not raw:
            raw.extend(text_page.extractRAWDICT()["blocks"])
        return raw[b]["lines"][r]["spans"]

    for b, block in enumerate(data["blocks"]):
        lines = []
        for r, row in enumerate(block.get("lines", [])):
            spans = row["spans"]
            font = max(spans, key=lambda s: len(s["text"].strip()))
            text = _line_text(spans, font, lambda: characters(b, r))
            if not text.strip():
                continue
            lines.append(PDFLine(
                text, tuple(row["bbox"]), font["font"], font["size"],
                bool(font["flags"] & fitz.TEXT_FONT_BOLD), number,
                bool(font["flags"] & fitz.TEXT_FONT_MONOSPACED),
            ))
        if lines:
            blocks.append(PDFBlock(lines))
    return PDFPage(number, data["width"], data["height"], blocks,
                   text_page.extractText().strip(), rotation=page.rotation)
