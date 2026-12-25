import main
from fastapi.testclient import TestClient
from db.models import Structure
from conftest import TEST_DOCS
from pdf_fixtures import make_pdf
from test_paragraphs import upload
from services.translation_repository import TranslationKey, Version


def test_library_lists_unique_books_after_restart():
    with TestClient(main.app) as c:
        assert c.get("/api/library").json() == []
        upload(c, TEST_DOCS / "sample.pdf")
        book_id = c.get("/api/library").json()[0]["book_id"]
        upload(c, TEST_DOCS / "sample.pdf", "other.pdf")
        assert c.get("/api/library").json()[0]["book_id"] == book_id
        upload(c, TEST_DOCS / "sample-2pages.pdf", "other.pdf")
    with TestClient(main.app) as c:
        books = c.get("/api/library").json()
        assert [b["total_pages"] for b in books] == [2, 1]
        assert all(b["filename"] == "other.pdf" for b in books)
        assert not {"text", "path", "fingerprint"} & books[0].keys()
        assert c.get("/api/library").json() == books
        assert not main.documents


def test_library_progress_by_language(client, tmp_path):
    path = make_pdf(tmp_path, [[(30, 80, f"Sample {i}.")] for i in range(4)])
    _, doc = upload(client, path)
    for page in [1, 4, 4]:
        doc["reader"].visit(page, None)

    def summary(language):
        return client.get("/api/library?language=" + language).json()[0]

    assert summary("fa")["translation_percent"] is None
    for i in range(1, 5):
        p = doc["paragraph_index"].page(i)[0]
    doc["translations"].save(TranslationKey.for_paragraph(p, "fa"), Version("ok"), expected=0)
    assert summary("fa")["reading_percent"] == 50
    assert summary("fa")["translation_percent"] == 25
    assert summary("de")["translation_percent"] == 0
    failed = TranslationKey.for_paragraph(p, "de")
    for revision, state in enumerate(("queued", "translating", "failed")):
        doc["translations"].transition(failed, state, expected=revision)
    assert summary("de")["translation_percent"] == 0
    with main.app.state.db.session(write=True) as session:
        session.get(Structure, doc["storage"].structure_id).structure_version = 1
    assert summary("fa")["translation_percent"] is None
    assert summary("fa")["last_page"] is None
    upload(client, path)
    assert summary("fa")["reading_percent"] == 0


def test_library_empty_page_has_no_translation_percent(client, tmp_path):
    _, doc = upload(client, make_pdf(tmp_path, [[]]))
    doc["paragraph_index"].page(1)
    assert client.get("/api/library").json()[0]["translation_percent"] is None
