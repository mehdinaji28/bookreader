import base64
from collections import OrderedDict
from threading import RLock

import fitz  # PyMuPDF

from . import pdf_cleanup, pdf_markers, pdf_structure, pdf_tables

# FastAPI dispatches PDF work to worker threads. Serialize access to MuPDF,
# including rendering and deletion, and keep only detached text in the LRU.
pdf_lock = RLock()
CACHE_SIZE = 20
PageCache = OrderedDict[int, pdf_structure.PDFPage]

# Every function opens the PDF with `with`, so it is closed even when an error
# is raised (for example a page out of range). On Windows a PDF left open
# cannot be deleted.


def _check_page(doc: "fitz.Document", page_number: int) -> None:
    if page_number < 1 or page_number > len(doc):
        raise ValueError(f"Page {page_number} out of range (1-{len(doc)})")


def get_pdf_info(file_path: str) -> dict:
    """اطلاعات کلی PDF"""
    with pdf_lock, fitz.open(file_path) as doc:
        # Sample consecutive pairs to cover both odd and even running titles.
        indices = range(len(doc)) if len(doc) <= 20 else [
            round(i * (len(doc) - 2) / 9) + offset
            for i in range(10) for offset in (0, 1)
        ]
        return {
            "profile": pdf_cleanup.collect_profile(pdf_structure.extract(doc[i]) for i in indices),
            "total_pages": len(doc),
            "title": doc.metadata.get("title", ""),
            "author": doc.metadata.get("author", ""),
        }


def _process(doc, number, profile):
    source = doc[number - 1]
    page = pdf_structure.extract(source)
    pdf_cleanup.remove_margins(page, profile)
    pdf_markers.attach_markers(source, page)
    pdf_tables.group_tables(source, page)
    pdf_cleanup.classify(page)
    pdf_cleanup.clean_body(page)
    return page


def read_structure(file_path: str, page_number: int, profile=frozenset(),
                   cache: PageCache | None = None) -> pdf_structure.PDFPage:
    if cache is None:
        cache = OrderedDict()
    with pdf_lock, fitz.open(file_path) as doc:
        _check_page(doc, page_number)

        def load(number):
            if number in cache:
                cache.move_to_end(number)
            else:
                cache[number] = _process(doc, number, profile)
                if len(cache) > CACHE_SIZE:
                    cache.popitem(last=False)
            return cache[number]

        page = load(page_number)
        if page_number > 1:
            pdf_cleanup.link(load(page_number - 1), page)
        if page_number < len(doc):
            pdf_cleanup.link(page, load(page_number + 1))
        cache.move_to_end(page_number)
        return page


def logical_paragraph(pages, number: int, index: int) -> pdf_structure.Paragraph:
    """Reconstruct from supplied linked pages without moving physical text."""
    by_number = {p.page_number: p for p in pages}
    page = by_number[number]
    while page.continues_from_previous and index == page.visible_indices[0]:
        number, index = page.continues_from_previous
        page = by_number[number]
    text = page.blocks[index].clean_text
    sources = [(number, index)]
    while page.continues_to_next and index == page.visible_indices[-1]:
        number, index = page.continues_to_next
        page = by_number[number]
        sources.append((number, index))
        text = pdf_cleanup.join_text(text, page.blocks[index].clean_text)
    return pdf_structure.Paragraph(text, sources)


def get_pdf_page_text(file_path: str, page_number: int, profile=None, cache=None) -> str:
    """استخراج متن یک صفحه از PDF (صفحه از 1 شروع می‌شه)"""
    if profile is None:
        profile = get_pdf_info(file_path)["profile"]
    return read_structure(file_path, page_number, profile, cache).clean_text


def get_pdf_page_image(file_path: str, page_number: int, zoom: float = 1.5) -> str:
    """رندر یک صفحه PDF به عنوان تصویر base64"""
    with pdf_lock, fitz.open(file_path) as doc:
        _check_page(doc, page_number)
        pix = doc[page_number - 1].get_pixmap(matrix=fitz.Matrix(zoom, zoom))
        return base64.b64encode(pix.tobytes("png")).decode("utf-8")
