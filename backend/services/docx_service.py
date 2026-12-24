from docx import Document

from .paragraphs import VirtualPages

PARAGRAPHS_PER_PAGE = 20  # a Word file has no real pages; 20 paragraphs = 1 page


def load_docx_pages(file_path: str, page_size: int = PARAGRAPHS_PER_PAGE) -> list[str]:
    """Read the whole Word file once and split it into virtual pages.

    main.py keeps the returned list for the document, so the file is not
    parsed again for every page.
    """
    return read_docx(file_path, page_size).pages


def read_docx(file_path: str, page_size: int = PARAGRAPHS_PER_PAGE) -> VirtualPages:
    result = VirtualPages()
    for i, paragraph in enumerate(Document(file_path).paragraphs):
        if paragraph.text.strip():
            result.originals[("docx", i)] = paragraph.text
            style = paragraph.style
            name = (style.name or "").lower() if style else ""
            if name.startswith("heading ") or name in {"title", "subtitle"}:
                result.kinds[("docx", i)] = "heading"
            elif name in {"code", "source code", "preformatted text"}:
                result.kinds[("docx", i)] = "code"
    items = list(result.originals.items())
    for start in range(0, len(items), page_size):
        result.append(items[start:start + page_size])
    if not items:
        result.append([])
    return result
