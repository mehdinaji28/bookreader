import fitz  # PyMuPDF
from pathlib import Path
import base64

def get_pdf_info(file_path: str) -> dict:
    """اطلاعات کلی PDF"""
    doc = fitz.open(file_path)
    info = {
        "total_pages": len(doc),
        "title": doc.metadata.get("title", ""),
        "author": doc.metadata.get("author", ""),
    }
    doc.close()
    return info

def get_pdf_page_text(file_path: str, page_number: int) -> str:
    """استخراج متن یک صفحه از PDF (صفحه از 1 شروع می‌شه)"""
    doc = fitz.open(file_path)
    if page_number < 1 or page_number > len(doc):
        raise ValueError(f"Page {page_number} out of range (1-{len(doc)})")
    page = doc[page_number - 1]
    text = page.get_text("text")
    doc.close()
    return text.strip()

def get_pdf_page_image(file_path: str, page_number: int, zoom: float = 1.5) -> str:
    """رندر یک صفحه PDF به عنوان تصویر base64"""
    doc = fitz.open(file_path)
    if page_number < 1 or page_number > len(doc):
        raise ValueError(f"Page {page_number} out of range")
    page = doc[page_number - 1]
    mat = fitz.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=mat)
    img_bytes = pix.tobytes("png")
    doc.close()
    return base64.b64encode(img_bytes).decode("utf-8")
