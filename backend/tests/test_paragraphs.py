from dataclasses import replace
from hashlib import sha256

import pytest
from docx import Document

import main
from pdf_fixtures import make_pdf
from services import pdf_service, epub_service
from test_epub import _chapter, _make_epub


def upload(client, path, name=None):
    response = client.post("/api/upload", files={"file": (name or path.name, path.read_bytes())})
    assert response.status_code == 200, response.text
    key = response.json()["document_id"]
    return key, main.documents[key]


def test_paragraph_source_contract():
    from services.paragraphs import Paragraph, Source
    sources = (Source(1, 0, 3, 5), Source(2, 0, 0, 2))
    p = Paragraph("doc", ("pdf", 1, 0), "ab cd", sources)
    assert p.sources == sources
    for args in [(0, 0, 0, 1), (2, 0, 4, 3)]:
        with pytest.raises(ValueError):
            Source(*args)
    with pytest.raises(ValueError):
        replace(p, sources=sources[::-1])


def test_upload_fingerprint(client, tmp_path):
    path = make_pdf(tmp_path, [[(30, 30, "Text")]])
    a, first = upload(client, path)
    b, second = upload(client, path, "another.pdf")
    digest = sha256(path.read_bytes()).hexdigest()
    assert a != b
    assert first["document_fingerprint"] == second["document_fingerprint"] == digest
    path.write_bytes(path.read_bytes() + b"\n")
    assert upload(client, path)[1]["document_fingerprint"] != digest


def test_paragraph_identity():
    from services.paragraphs import Paragraph, Source
    p = Paragraph("doc", ("docx", 0), "same", (Source(1, 0, 0, 4),))
    assert p.paragraph_id == replace(p).paragraph_id
    assert p.paragraph_id != replace(p, anchor=("docx", 1)).paragraph_id
    assert p.paragraph_id != replace(p, structure_version=2).paragraph_id
    assert p.content_hash != replace(p, text="else").content_hash


def test_spaced_chapter_heading(tmp_path):
    path = make_pdf(tmp_path, [[(40, 60, "Chapter    1", 22, "hebo"),
                                (40, 180, "This is the body of this chapter."),
                                (40, 230, "Total    1"), (40, 290, "Chapter    2", 12, "cour")]])
    page = pdf_service.read_structure(path, 1)
    assert [b.kind for b in page.blocks] == ["heading", "body", "protected", "code"]


def test_pdf_chain_from_middle(client, tmp_path, monkeypatch):
    from services.pdf_structure import PDFPage, PDFBlock, PDFLine
    pages = [[(40, 740, "An under-")], [(40, 100, "standing.")]]
    _, doc = upload(client, make_pdf(tmp_path, pages))
    index = doc["paragraph_index"]
    p, = index.page(2)
    assert p.text == "An understanding."
    assert p == index.page(1)[0]
    assert p.sources[1].page == 2

    # Synthetic tall text blocks exercise eviction while following real links.
    def process(doc, number, profile):
        line = PDFLine("word", (40, 60, 200, 760), "Helvetica", 12, False, number)
        return PDFPage(number, 600, 800, [PDFBlock([line])], "word")

    _, doc = upload(client, make_pdf(tmp_path, [pages[0]] * 24, "long.pdf"))
    monkeypatch.setattr(pdf_service, "_process", process)
    index = doc["paragraph_index"]
    middle, = index.page(13)
    assert middle.text == " ".join(["word"] * 24)
    assert index.page(1)[0] == index.page(24)[0] == middle
    assert len(doc["page_cache"]) <= 20


def test_docx_virtual_boundaries(client, tmp_path):
    book = Document()
    book.add_paragraph("")
    for _ in range(21):
        book.add_paragraph("same\nline")
    path = tmp_path / "sample.docx"
    book.save(path)
    _, doc = upload(client, path)
    index = doc["paragraph_index"]
    assert doc["pages"] == ["\n\n".join(["same\nline"] * 20), "same\nline"]
    assert index.page(1)[0].anchor == ("docx", 1)
    assert len({p.paragraph_id for n in (1, 2) for p in index.page(n)}) == 21
    for n in (1, 2):
        for p in index.page(n):
            s, = p.sources
            assert doc["pages"][n-1][s.start:s.end] == p.text


def test_epub_long_paragraph_sources(client, tmp_path):
    text = "Some words. " * 620 + "End."
    chapter = _chapter("Title", [text])
    path = tmp_path / "test.epub"
    _make_epub(path, [chapter], [chapter])
    _, doc = upload(client, path)
    assert doc["pages"] == epub_service._split(["Title", text])
    index = doc["paragraph_index"]
    p = index.page(len(doc["pages"]))[-1]
    assert p.text == text and len(p.sources) >= 3
    for s in p.sources:
        assert p in index.page(s.page)
        assert doc["pages"][s.page-1][s.start:s.end] in text


def test_index_out_of_order(client, tmp_path):
    path = make_pdf(tmp_path, [[(40, 100, "First.")], [], [(40, 100, "Last.")]])
    key, doc = upload(client, path)
    _, other = upload(client, path)
    index = doc["paragraph_index"]
    assert not doc["page_cache"] and not index.complete
    last, = index.page(3)
    assert index.page(3) == (last,)
    first, = index.page(1)
    assert not index.complete
    assert not index.page(2) and index.complete
    assert index.ids == (first.paragraph_id, last.paragraph_id)
    assert index.get(last.paragraph_id) == last
    with pytest.raises(KeyError):
        index.get("unknown")
    assert other["paragraph_index"].page(3) == (last,)
    client.delete(f"/api/document/{key}")
    assert not index.ids and not other["paragraph_index"].ids
    with pytest.raises(ValueError, match="closed"):
        other["paragraph_index"].page(3)


def test_virtual_block_kinds(client, tmp_path):
    chapter = _chapter("Title", ["Sentence.", "<pre>  code()</pre>"])
    path = tmp_path / "kinds.epub"
    _make_epub(path, [chapter], [chapter])
    _, doc = upload(client, path)
    assert [p.kind for p in doc["paragraph_index"].page(1)] == ["heading", "body", "code"]
    book = Document()
    book.add_heading("Heading", 1)
    book.add_paragraph("Body")
    path = tmp_path / "kinds.docx"
    book.save(path)
    _, doc = upload(client, path)
    assert [p.kind for p in doc["paragraph_index"].page(1)] == ["heading", "body"]
