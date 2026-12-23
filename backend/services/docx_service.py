from docx import Document

PARAGRAPHS_PER_PAGE = 20  # a Word file has no real pages; 20 paragraphs = 1 page


def load_docx_pages(file_path: str, page_size: int = PARAGRAPHS_PER_PAGE) -> list[str]:
    """Read the whole Word file once and split it into virtual pages.

    main.py keeps the returned list for the document, so the file is not
    parsed again for every page.
    """
    doc = Document(file_path)
    paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
    pages = [
        "\n\n".join(paragraphs[start:start + page_size])
        for start in range(0, len(paragraphs), page_size)
    ]
    return pages or [""]
