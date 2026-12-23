import ebooklib
from ebooklib import epub
from bs4 import BeautifulSoup
from typing import List

def get_epub_info(file_path: str) -> dict:
    """اطلاعات کلی EPUB"""
    book = epub.read_epub(file_path, options={"ignore_ncx": True})
    chapters = [
        item for item in book.get_items()
        if item.get_type() == ebooklib.ITEM_DOCUMENT
    ]
    return {
        "total_pages": len(chapters),
        "title": book.get_metadata("DC", "title")[0][0] if book.get_metadata("DC", "title") else "",
    }

def get_epub_page_text(file_path: str, page_number: int) -> str:
    """استخراج متن یک فصل از EPUB"""
    book = epub.read_epub(file_path, options={"ignore_ncx": True})
    chapters = [
        item for item in book.get_items()
        if item.get_type() == ebooklib.ITEM_DOCUMENT
    ]
    if page_number < 1 or page_number > len(chapters):
        raise ValueError(f"Page {page_number} out of range (1-{len(chapters)})")
    chapter = chapters[page_number - 1]
    soup = BeautifulSoup(chapter.get_content(), "html.parser")
    return soup.get_text(separator="\n").strip()
