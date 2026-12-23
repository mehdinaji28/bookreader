from docx import Document
from typing import List

def get_docx_info(file_path: str) -> dict:
    """اطلاعات کلی فایل Word"""
    doc = Document(file_path)
    paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
    # تقسیم پاراگراف‌ها به صفحات مجازی (هر 20 پاراگراف = 1 صفحه)
    page_size = 20
    total_pages = max(1, (len(paragraphs) + page_size - 1) // page_size)
    return {
        "total_pages": total_pages,
        "total_paragraphs": len(paragraphs),
    }

def get_docx_page_text(file_path: str, page_number: int, page_size: int = 20) -> str:
    """استخراج متن یک صفحه مجازی از Word"""
    doc = Document(file_path)
    paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
    start = (page_number - 1) * page_size
    end = start + page_size
    page_paragraphs = paragraphs[start:end]
    return "\n\n".join(page_paragraphs)
