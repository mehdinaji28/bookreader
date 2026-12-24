import re

from bs4 import BeautifulSoup, NavigableString, Tag
from ebooklib import epub

from .paragraphs import VirtualPages

# Display limit only. Translation budgets are independent of page boundaries.
MAX_PAGE_CHARS = 3000

# Tags that start a new paragraph. Anything else (em, a, span...) is inline.
_BLOCK_TAGS = {
    "address", "article", "aside", "blockquote", "body", "caption", "dd", "div",
    "dl", "dt", "figcaption", "figure", "footer", "h1", "h2", "h3", "h4", "h5",
    "h6", "header", "hr", "li", "main", "nav", "ol", "p", "section", "table",
    "td", "th", "tr", "ul",
}
_SKIP_TAGS = {"head", "script", "style", "title"}


def load_epub_pages(file_path: str) -> list[str]:
    """Read the whole EPUB once and return its pages in reading order.

    - Chapters come in spine order (the book's reading order), not in the
      order the files happen to be stored in.
    - The navigation page (table of contents) is left out.
    - Chapters without text (a cover image) are left out.
    - A long chapter is split between paragraphs (MAX_PAGE_CHARS).
    main.py keeps the list, so the file is not parsed again for every page.
    """
    return read_epub(file_path).pages


def read_epub(file_path: str) -> VirtualPages:
    book = epub.read_epub(file_path, options={"ignore_ncx": True})
    result = VirtualPages()
    for section, (idref, _linear) in enumerate(book.spine):
        item = book.get_item_with_id(idref)
        if item is None or _is_nav(item):
            continue
        kinds = []
        paragraphs = _paragraphs(item.get_content(), kinds)
        for i, kind in enumerate(kinds):
            result.kinds[("epub", section, i)] = kind
        _paginate(result, section, paragraphs)
    if not result.pages:
        result.append([])
    return result


def _is_nav(item) -> bool:
    return isinstance(item, epub.EpubNav) or "nav" in getattr(item, "properties", [])


def _paragraphs(html: bytes, kinds: list[str] | None = None) -> list[str]:
    """Every piece of text in the chapter, in order, grouped into paragraphs.

    Walks all text nodes, so nothing is dropped: table cells, loose text
    next to a block, captions. A block tag starts a new paragraph, <br> keeps
    a line break, <pre> keeps its layout; other whitespace from the HTML
    source collapses to single spaces, as a browser shows it.
    """
    soup = BeautifulSoup(html, "html.parser")
    paragraphs: list[str] = []
    buffer: list[str] = []

    def flush(kind: str) -> None:
        lines = (" ".join(line.split()) for line in "".join(buffer).split("\n"))
        text = "\n".join(line for line in lines if line)
        buffer.clear()
        if text:
            paragraphs.append(text)
            if kinds is not None:
                kinds.append(kind)

    def walk(node, kind="body") -> None:
        for child in node.children:
            if isinstance(child, NavigableString):
                if type(child) is NavigableString:  # not a comment or doctype
                    buffer.append(re.sub(r"\s+", " ", str(child)))
                continue
            if not isinstance(child, Tag) or child.name in _SKIP_TAGS:
                continue
            if child.name == "br":
                buffer.append("\n")
            elif child.name == "pre":
                flush(kind)
                text = child.get_text().strip("\n")
                if text.strip():
                    paragraphs.append(text)
                    if kinds is not None:
                        kinds.append("code")
            elif child.name in _BLOCK_TAGS:
                flush(kind)
                child_kind = "heading" if re.fullmatch("h[1-6]", child.name) else kind
                walk(child, child_kind)
                flush(child_kind)
            else:
                walk(child, kind)

    walk(soup.body or soup)
    flush("body")
    return paragraphs


def _split(paragraphs: list[str]) -> list[str]:
    """Group paragraphs into pages of at most MAX_PAGE_CHARS.

    Pages break between paragraphs. A paragraph that alone is longer than a
    page (a chapter written with <br/> lines, say) is broken first, so no page
    is ever longer than MAX_PAGE_CHARS.
    """
    result = VirtualPages()
    _paginate(result, 0, paragraphs)
    return result.pages


def _paginate(result: VirtualPages, section: int, paragraphs: list[str]):
    def pieces():
        for i, paragraph in enumerate(paragraphs):
            anchor = ("epub", section, i)
            result.originals[anchor] = paragraph
            for piece in _break_long(paragraph):
                yield anchor, piece

    current = []
    size = 0
    for anchor, piece in pieces():
        added = len(piece) + (2 if current else 0)  # "\n\n" between paragraphs
        if current and size + added > MAX_PAGE_CHARS:
            result.append(current)
            current, size = [], 0
            added = len(piece)
        current.append((anchor, piece))
        size += added
    if current:
        result.append(current)


# How a too-long text is broken, gentlest first: (split pattern, joiner).
_BREAKS = [
    (r"\n", "\n"),                 # its lines (<br/>)
    (r"(?<=[.!?؟])\s+", " "),       # its sentences
    (r"\s+", " "),                  # its words
]


def _break_long(text: str, limit: int = MAX_PAGE_CHARS) -> list[str]:
    """Pieces of at most `limit` characters, cut at the gentlest place possible."""
    if len(text) <= limit:
        return [text]
    for pattern, joiner in _BREAKS:
        units = [u for u in re.split(pattern, text) if u.strip()]
        if len(units) > 1:
            small = [piece for unit in units for piece in _break_long(unit, limit)]
            return _pack(small, joiner, limit)
    # one "word" longer than a page: nothing gentler is left
    return [text[i:i + limit] for i in range(0, len(text), limit)]


def _pack(units: list[str], joiner: str, limit: int) -> list[str]:
    """Join neighbouring units with `joiner` while the result fits in `limit`."""
    packed: list[str] = []
    for unit in units:
        if packed and len(packed[-1]) + len(joiner) + len(unit) <= limit:
            packed[-1] += joiner + unit
        else:
            packed.append(unit)
    return packed
