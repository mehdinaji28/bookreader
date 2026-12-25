"""Stable identities and physical slices. Offsets refer to page text, not model input."""
from dataclasses import dataclass, field
from hashlib import sha256
import json
import re

STRUCTURE_VERSION = 1
Anchor = tuple[str | int, ...]
Grid = tuple[tuple[str, ...], ...]

# Shared by extraction, response validation and the text-only repair pass.
_UNIT = (
    r"(?:[kKMGTPE]?i?[Bb](?:/s|ps)?|[kMGT]?Hz|[kKmMbBtT]|°[CF]|"
    r"[kcmnµμu]?m[²³]?|[kmnµμu]?g|[mµμu]?[Ll]|[mnµμu]?s|min|h|"
    r"[kMGmµμ]?(?:W|Wh|V|A|Ah|J|Pa)|mol|lb|oz|ft|mph|"
    # Parts per million/billion/trillion/quadrillion and revolutions per minute/second.
    r"(?i:pp[mbtq]|rp[ms]))"
)
QUANTITY = re.compile(
    r"[+−-]?(?:\d+(?:[.,٫٬]\d+)*|[.٫]\d+)"
    rf"(?:[ \t\u00a0]*(?:[%٪]|{_UNIT}(?:/{_UNIT})?(?![A-Za-z²³])))?"
)


# Footnote markers: superscript digits and letters, without q.
SUPERSCRIPT_LETTERS = "ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻ"
SUPERSCRIPTS = "⁰¹²³⁴⁵⁶⁷⁸⁹" + SUPERSCRIPT_LETTERS
_NO_MARKERS = str.maketrans("", "", SUPERSCRIPTS)


def has_letters(text):
    """A raised note label such as ᵃ is not a word to translate."""
    return any(ch.isalpha() for ch in text.translate(_NO_MARKERS))


def has_words(value):
    """Whether a cell holds more than quantities, units, symbols and note labels."""
    return has_letters(QUANTITY.sub("", value.translate(_NO_MARKERS)))


def text_cells(grid):
    """Keep empty cells, quantities and numeric units such as 7B local."""
    for r, row in enumerate(grid or ()):
        for c, value in enumerate(row):
            if has_words(value):
                yield f"r{r}c{c}", value


@dataclass(frozen=True, order=True)
class Source:
    page: int
    block: int
    start: int
    end: int

    def __post_init__(self):
        if self.page < 1 or self.block < 0 or not 0 <= self.start < self.end:
            raise ValueError("Invalid page source")


@dataclass(frozen=True)
class Paragraph:
    document_fingerprint: str
    anchor: Anchor
    text: str
    sources: tuple[Source, ...]
    kind: str = "body"
    structure_version: int = STRUCTURE_VERSION
    cells: Grid | None = None
    spans: tuple[tuple[str, tuple[int, int]], ...] = ()
    estimated_grid: bool = False
    paragraph_id: str = field(init=False)
    content_hash: str = field(init=False)

    @property
    def translatable(self):
        if self.kind == "table":
            return any(text_cells(self.cells))
        return self.kind not in {"code", "protected"} and has_letters(self.text)

    def __post_init__(self):
        if not self.text.strip() or not self.sources or not self.anchor:
            raise ValueError("A paragraph needs text, origin and sources")
        for a, b in zip(self.sources, self.sources[1:]):
            if b.page < a.page or (b.page == a.page and b.start < a.end):
                raise ValueError("Unordered or overlapping sources")
        identity = json.dumps([self.document_fingerprint, self.structure_version, self.anchor])
        object.__setattr__(self, "paragraph_id", sha256(identity.encode()).hexdigest())
        object.__setattr__(self, "content_hash", sha256(self.text.encode()).hexdigest())


class VirtualPages:
    """Collect original paragraphs and physical slices during DOCX/EPUB pagination."""

    def __init__(self):
        self.pages: list[str] = []
        self.originals: dict[Anchor, str] = {}
        self.kinds: dict[Anchor, str] = {}
        self.sources: dict[Anchor, list[Source]] = {}

    def append(self, pieces: list[tuple[Anchor, str]]):
        offset = 0
        for block, (anchor, text) in enumerate(pieces):
            source = Source(len(self.pages) + 1, block, offset, offset + len(text))
            self.sources.setdefault(anchor, []).append(source)
            offset = source.end + 2
        self.pages.append("\n\n".join(text for _, text in pieces))

    def paragraphs(self, fingerprint):
        for anchor, sources in self.sources.items():
            yield Paragraph(fingerprint, anchor, self.originals[anchor], tuple(sources),
                            self.kinds.get(anchor, "body"))
