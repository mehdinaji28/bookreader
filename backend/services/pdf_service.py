import base64

import fitz  # PyMuPDF

# Every function opens the PDF with `with`, so it is closed even when an error
# is raised (for example a page out of range). On Windows a PDF left open
# cannot be deleted.


def _check_page(doc: "fitz.Document", page_number: int) -> None:
    if page_number < 1 or page_number > len(doc):
        raise ValueError(f"Page {page_number} out of range (1-{len(doc)})")


def get_pdf_info(file_path: str) -> dict:
    """اطلاعات کلی PDF"""
    with fitz.open(file_path) as doc:
        return {
            "total_pages": len(doc),
            "title": doc.metadata.get("title", ""),
            "author": doc.metadata.get("author", ""),
        }


def get_pdf_page_text(file_path: str, page_number: int) -> str:
    """استخراج متن یک صفحه از PDF (صفحه از 1 شروع می‌شه)"""
    with fitz.open(file_path) as doc:
        _check_page(doc, page_number)
        return doc[page_number - 1].get_text("text").strip()


def get_pdf_page_image(file_path: str, page_number: int, zoom: float = 1.5) -> str:
    """رندر یک صفحه PDF به عنوان تصویر base64"""
    with fitz.open(file_path) as doc:
        _check_page(doc, page_number)
        pix = doc[page_number - 1].get_pixmap(matrix=fitz.Matrix(zoom, zoom))
        return base64.b64encode(pix.tobytes("png")).decode("utf-8")
