from dataclasses import replace
from pathlib import Path

import main
import pytest
from sqlalchemy import text

from conftest import TEST_DOCS
from test_paragraphs import upload
from test_paragraph_api import setup_book, rows
from test_pdf_tables import grid
from test_epub import _make_epub, _chapter


def query(sql):
    with main.app.state.db.session() as session:
        return session.execute(text(sql)).all()


def test_renamed_upload_reuses_book(client, tmp_path):
    a, first = upload(client, TEST_DOCS / "sample.pdf")
    copy = tmp_path / "copy.pdf"
    copy.write_bytes((TEST_DOCS / "sample.pdf").read_bytes())
    b, second = upload(client, copy)
    assert a != b and first["book_id"] == second["book_id"]
    _, other = upload(client, TEST_DOCS / "sample-2pages.pdf", "copy.pdf")
    assert other["book_id"] != first["book_id"]
    assert client.post("/api/upload", files={"file": ("bad.pdf", b"bad")}).status_code >= 400
    assert query("select count(*) from uploads") == [(3,)]


def test_persist_cross_page_sources_in_reverse_order(client, tmp_path):
    url, doc = setup_book(client, tmp_path)
    pid = rows(client, url, 2)[0]["paragraph_id"]
    assert query("select indexed from pages where page=1") == [(0,)]
    assert rows(client, url)[1]["paragraph_id"] == pid
    assert query("select page from paragraph_sources where paragraph_id in "
                 "(select paragraph_id from paragraphs where text='A story about two people.') "
                 "order by ordinal") == [(1,), (2,)]
    assert doc["paragraph_index"].get(pid).text == "A story about two people."


def test_virtual_and_empty_pages_roundtrip(client, tmp_path):
    from docx import Document
    docx = Document()
    docx.add_paragraph("Long text. " * 1200)
    docx.save(tmp_path / "long.docx")
    chapter = _chapter("chapter", ["Long text. " * 1200])
    _make_epub(tmp_path / "long.epub", [chapter], [chapter])
    for name in ("long.docx", "long.epub"):
        _, doc = upload(client, tmp_path / name)
        index = doc["paragraph_index"]
        index.advance(1, index.total_pages)
        _, reopened = upload(client, tmp_path / name)
        assert reopened["paragraph_index"].page(1) == index.page(1)
        # DOCX paginates by paragraph count. Only EPUB splits a single long paragraph.
        n = len(index.page(index.total_pages)[-1].sources)
        assert (n > 1) == name.endswith(".epub")
        assert query("select count(*) from paragraph_sources where paragraph_id in "
                     "(select paragraph_id from paragraphs where length(text)>10000) "
                     "group by paragraph_id order by count(*)")[-1][0] == n
    url, _ = setup_book(client, tmp_path)
    assert not rows(client, url, 3)
    assert query("select count(*) from pages where page=3 and indexed=1")[0][0] >= 1


def test_resegmentation_keeps_old_structure(client, tmp_path, monkeypatch):
    from services import paragraph_index
    url, doc = setup_book(client, tmp_path)
    p = doc["paragraph_index"].page(1)[0]
    with pytest.raises(ValueError):
        doc["storage"].save_page(1, [replace(p, text="Different")])
    monkeypatch.setattr(paragraph_index, "PDF_STRUCTURE_VERSION", 99)
    _, new = upload(client, Path(doc["path"]))
    assert new["paragraph_index"].page(1)[0].paragraph_id != p.paragraph_id
    assert query("select count(*) from structures") == [(2,)]
    assert query("select count(*) from paragraphs where text='First.'") == [(2,)]


def test_table_layout_survives_reopen(client, tmp_path):
    from db.models import StoredParagraph
    path = grid(tmp_path, merged=True)
    _, doc = upload(client, path)
    p = doc["paragraph_index"].page(1)[1]
    _, second = upload(client, path)
    assert second["paragraph_index"].page(1)[1].cells == p.cells
    with main.app.state.db.session() as session:
        data = session.get(StoredParagraph, p.paragraph_id).table_json
        assert data["cells"][0][1] == "" and data["spans"]
    with pytest.raises(ValueError):
        doc["storage"].save_page(1, [replace(p, cells=(("altered",),))])


@pytest.mark.parametrize("version", [3, 4, 5, 6, 7, 8])
def test_pdf_reopens_with_new_structure(client, monkeypatch, version):
    from db import library
    from services import paragraph_index
    from services.translation_repository import TranslationKey, Version
    assert paragraph_index.PDF_STRUCTURE_VERSION == library.PDF_STRUCTURE_VERSION == 9
    with monkeypatch.context() as old:
        for module in (library, paragraph_index):
            old.setattr(module, "PDF_STRUCTURE_VERSION", version)
        key, doc = upload(client, TEST_DOCS / "sample.pdf")
        p = doc["paragraph_index"].page(1)[0]
        doc["reader"].visit(1, p.paragraph_id)
        doc["translations"].save(TranslationKey.for_paragraph(p, "fa"), Version("old"), expected=0)
        client.post(f"/api/document/{key}/release")
    book, = client.get("/api/library").json()
    assert book["document_id"] == key and book["last_page"] is None
    info = client.post(f"/api/library/{key}/open").json()
    assert info["last_page"] is None
    assert not any(r["text"] for r in rows(client, "/api/document/" + info["document_id"]))
    assert query("select count(*) from uploads") == [(1,)]
    assert query("select text from translations") == [("old",)]
    assert client.delete("/api/document/" + key).is_success
    assert query("select count(*) from structures") == query("select count(*) from translations") == [(0,)]


def test_docx_keeps_translations(client, tmp_path):
    from docx import Document
    from services.translation_repository import TranslationKey, Version
    docx = Document()
    docx.add_paragraph("A sentence.")
    docx.add_paragraph("26")
    docx.save(tmp_path / "book.docx")
    key, doc = upload(client, tmp_path / "book.docx")
    first, number = doc["paragraph_index"].page(1)
    doc["reader"].visit(1, first.paragraph_id)
    doc["translations"].save(TranslationKey.for_paragraph(first, "fa"), Version("ok"), expected=0)
    # Rows saved before this rule counted a bare number as translatable text.
    with main.app.state.db.session(write=True) as session:
        session.execute(text("update paragraphs set translatable=1"))
    client.post(f"/api/document/{key}/release")
    info = client.post(f"/api/library/{key}/open").json()
    url = "/api/document/" + info["document_id"]
    assert info["last_paragraph_id"] == first.paragraph_id
    assert [r["text"] for r in rows(client, url)] == ["ok", ""]
    assert client.get("/api/library").json()[0]["translation_percent"] == 100
