import re

from bs4 import BeautifulSoup, NavigableString, Tag
from ebooklib import epub

# A chapter longer than this is split into several pages, between paragraphs,
# so one page fits a translation prompt. A single paragraph is never cut, so a
# page holding one very long paragraph can still be longer than this.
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
    book = epub.read_epub(file_path, options={"ignore_ncx": True})
    pages: list[str] = []
    for idref, _linear in book.spine:
        item = book.get_item_with_id(idref)
        if item is None or _is_nav(item):
            continue
        paragraphs = _paragraphs(item.get_content())
        pages.extend(_split(paragraphs))
    return pages or [""]


def _is_nav(item) -> bool:
    return isinstance(item, epub.EpubNav) or "nav" in getattr(item, "properties", [])


def _paragraphs(html: bytes) -> list[str]:
    """Every piece of text in the chapter, in order, grouped into paragraphs.

    Walks all text nodes, so nothing is dropped: table cells, loose text
    next to a block, captions. A block tag starts a new paragraph, <br> keeps
    a line break, <pre> keeps its layout; other whitespace from the HTML
    source collapses to single spaces, as a browser shows it.
    """
    soup = BeautifulSoup(html, "html.parser")
    paragraphs: list[str] = []
    buffer: list[str] = []

    def flush() -> None:
        lines = (" ".join(line.split()) for line in "".join(buffer).split("\n"))
        text = "\n".join(line for line in lines if line)
        buffer.clear()
        if text:
            paragraphs.append(text)

    def walk(node) -> None:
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
                flush()
                text = child.get_text().strip("\n")
                if text.strip():
                    paragraphs.append(text)
            elif child.name in _BLOCK_TAGS:
                flush()
                walk(child)
                flush()
            else:
                walk(child)

    walk(soup.body or soup)
    flush()
    return paragraphs


def _split(paragraphs: list[str]) -> list[str]:
    """Group paragraphs into pages of at most MAX_PAGE_CHARS (whole paragraphs only)."""
    pages: list[str] = []
    current: list[str] = []
    size = 0
    for paragraph in paragraphs:
        added = len(paragraph) + (2 if current else 0)  # "\n\n" between paragraphs
        if current and size + added > MAX_PAGE_CHARS:
            pages.append("\n\n".join(current))
            current, size = [], 0
            added = len(paragraph)
        current.append(paragraph)
        size += added
    if current:
        pages.append("\n\n".join(current))
    return pages
