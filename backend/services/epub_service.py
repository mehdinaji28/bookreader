from bs4 import BeautifulSoup
from ebooklib import epub

# A chapter longer than this is split into several pages, between paragraphs,
# so one page fits a translation prompt. A single paragraph is never cut, so a
# page holding one very long paragraph can still be longer than this.
MAX_PAGE_CHARS = 3000

_BLOCK_TAGS = ["p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "pre", "div"]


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
    """Text of each innermost block element (paragraph, heading, list item...)."""
    soup = BeautifulSoup(html, "html.parser")
    blocks = [
        el for el in soup.find_all(_BLOCK_TAGS)
        if el.find(_BLOCK_TAGS) is None  # innermost only, so no text appears twice
    ]
    if not blocks:  # text straight in <body>, no block tags
        return [line.strip() for line in soup.get_text("\n").splitlines() if line.strip()]
    texts = (" ".join(el.get_text().split()) for el in blocks)
    return [t for t in texts if t]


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
