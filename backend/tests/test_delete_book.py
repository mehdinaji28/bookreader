from pathlib import Path
import pytest
import main
from test_document_storage import query
from test_paragraph_api import setup_book
from test_paragraphs import upload
from conftest import TEST_DOCS
from services.translation_repository import TranslationKey, Version


def test_delete_book_after_restart_and_retry(client, tmp_path, monkeypatch):
    url, doc = setup_book(client, tmp_path)
    original = tmp_path / "source.pdf"
    original.write_bytes(Path(doc["path"]).read_bytes())
    second_id, second = upload(client, original)
    unrelated, other = upload(client, TEST_DOCS / "sample.docx")
    p = doc["paragraph_index"].page(1)[0]
    for lang in ("fa", "de"):
        doc["translations"].save(TranslationKey.for_paragraph(p, lang), Version("saved"), expected=0)
    doc["reader"].visit(1, p.paragraph_id)
    original_unlink = Path.unlink
    removed = []

    def fail_second(path, *args, **kwargs):
        if removed:
            raise PermissionError("locked")
        removed.append(path)
        original_unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", fail_second)
        assert client.delete(url).status_code == 409
    assert len(removed) == 1
    assert query("select count(*) from translations") == [(2,)]
    assert query("select count(*) from uploads") == [(3,)]
    main.documents.clear()
    assert client.delete(url).status_code == 200
    assert not Path(doc["path"]).exists() and not Path(second["path"]).exists()
    assert original.exists() and Path(other["path"]).exists()
    for table in ("translations", "paragraph_sources", "paragraphs", "pages"):
        assert query("select count(*) from " + table) == [(0,)]
    assert query("select doc_id from uploads") == [(unrelated,)]
    assert client.delete("/api/document/" + second_id).status_code == 404


def test_delete_invalidates_every_session(client, tmp_path):
    url, doc = setup_book(client, tmp_path)
    second_id, second = upload(client, Path(doc["path"]))
    assert client.delete(url).status_code == 200
    assert client.get("/api/document/" + second_id + "/info").status_code == 404
    assert not Path(second["path"]).exists()


def test_library_delete_with_reopened_readers(client, monkeypatch):
    path = TEST_DOCS / "sample.pdf"
    key, doc = upload(client, path)
    upload(client, path)
    for _ in range(2):
        assert client.post(f"/api/library/{key}/open").is_success
    paragraph = doc["paragraph_index"].page(1)[0]
    repo = doc["translations"]
    target = TranslationKey.for_paragraph(paragraph, "fa")
    with monkeypatch.context() as patch:
        def locked(*args, **kwargs):
            raise PermissionError()
        patch.setattr(Path, "unlink", locked)
        assert client.delete("/api/document/" + key).status_code == 409
    assert client.delete("/api/document/" + key).is_success
    assert not main.documents and path.exists()
    with pytest.raises((ValueError, RuntimeError)):
        repo.save(target, Version("late"), expected=0)
    assert client.get("/api/library").json() == []
