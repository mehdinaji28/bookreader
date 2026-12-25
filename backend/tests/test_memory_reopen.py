"""Exercise real SQLite files while both app instances are confined to tmp_path."""
from pathlib import Path
import tracemalloc

import main
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text

from conftest import TEST_DOCS
from pdf_fixtures import make_pdf
from test_epub import _make_epub, _chapter
from test_paragraph_api import fake, rows, stream
from test_paragraphs import upload
from services.translation_repository import TranslationKey, Version


def test_large_book_page_reads_stay_bounded(client, tmp_path, mock_ollama):
    path = make_pdf(tmp_path, [[(30, 70 + 90*j, f"Sample {i} and {j}.")
                               for j in range(6)] for i in range(30)])
    key, doc = upload(client, path)
    url = f"/api/document/{key}"
    repo = doc["translations"]
    p = doc["paragraph_index"].page(1)[0]
    target = TranslationKey.for_paragraph(p, "fa")
    repo.save(target, Version("saved"), expected=0)
    tracemalloc.start()
    try:
        for i in range(1, 31):
            doc["paragraph_index"].page(i)
            if i == 10:
                warm = tracemalloc.get_traced_memory()[0]
        print("Python bytes after 10/30 pages:", warm, tracemalloc.get_traced_memory()[0])
    finally:
        tracemalloc.stop()
    assert len(doc["page_cache"]) <= 20 and 1 not in doc["page_cache"]
    calls = fake(mock_ollama, {"response": "unexpected", "done": True})
    queries = []
    engine = doc["storage"].db.engine

    def count(conn, cursor, statement, params, ctx, many):
        if "FROM translations" in statement:
            queries.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        assert rows(client, url)[0]["text"] == "saved"
        assert len(queries) == 1
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert stream(client, url, paragraph_id=p.paragraph_id)[-1]["type"] == "done"
    assert not calls
    assert client.post(url + "/release").status_code == 200
    assert not doc["page_cache"] and key not in main.documents
    assert Path(doc["path"]).exists()
    fresh, _ = upload(client, path)
    assert rows(client, "/api/document/" + fresh)[0]["text"] == "saved"


def test_storage_failure_never_leaks_text_or_reports_success(client, tmp_path, mock_ollama, caplog):
    path = make_pdf(tmp_path, [[(50, 90, "SECRET_SOURCE.")]])
    key, doc = upload(client, path)
    url = f"/api/document/{key}"
    pid = rows(client, url)[0]["paragraph_id"]
    fake(mock_ollama, {"response": "SECRET_OUTPUT", "done": True})
    with doc["storage"].db.session(write=True) as session:
        session.execute(text("create trigger fail before update of text on translations "
                             "begin select raise(abort,'SECRET_SQL'); end"))
    events = stream(client, url, paragraph_id=pid)
    assert events[-1]["type"] == "error"
    assert "SECRET_" not in str(events[-1]) + caplog.text
    assert not rows(client, url)[0]["text"]
    from db.engine import Database, StorageError
    corrupt = tmp_path / "corrupt.sqlite3"
    corrupt.write_bytes(b"SECRET_INVALID_DATABASE" * 50)
    db = Database(corrupt)
    with pytest.raises(StorageError) as err:
        db.start()
    assert "SECRET_" not in str(err.value)
    db.close()
    assert corrupt.read_bytes() == b"SECRET_INVALID_DATABASE" * 50


@pytest.mark.parametrize("ext", ["pdf", "docx", "epub"])
def test_reopen_across_formats_end_to_end(tmp_path, mock_ollama, ext):
    if ext == "epub":
        chapter = _chapter("Title", ["Sentence."])
        path = tmp_path / "source.epub"
        _make_epub(path, [chapter], [chapter])
    else:
        path = TEST_DOCS / ("sample." + ext)
    seen = fake(mock_ollama, {"response": "translated", "done": True})
    with TestClient(main.app) as client:
        key, _ = upload(client, path)
        url = "/api/document/" + key
        pid = rows(client, url)[0]["paragraph_id"]
        response = stream(client, url, paragraph_id=pid)
        revision = response[-2]["entry"]["revision"]
        assert client.post(f"{url}/paragraphs/{pid}/versions", json={
            "action": "edit", "text": "my words", "revision": revision}).status_code == 200
        assert client.post(url + "/position", json={"page": 1, "paragraph_id": pid}).status_code == 200
    assert not main.documents
    with TestClient(main.app) as client:
        key, _ = upload(client, path, "renamed." + ext)
        url = "/api/document/" + key
        assert client.get(url + "/info").json()["last_paragraph_id"] == pid
        entry = rows(client, url)[0]
        assert entry["text"] == "my words" and not entry["can_undo"]
        assert stream(client, url, paragraph_id=pid, model="other")[-1]["type"] == "done"
        assert sum(r.url.path == "/api/generate" for r in seen) == 1


def test_reopened_pdf_accepts_persisted_id_before_first_page(client, tmp_path, mock_ollama):
    path = make_pdf(tmp_path, [[(30, 80, "Saved paragraph.")]])
    key, doc = upload(client, path)
    pid = rows(client, "/api/document/" + key)[0]["paragraph_id"]
    fake(mock_ollama, {"response": "saved", "done": True})
    stream(client, "/api/document/" + key, paragraph_id=pid)
    new, _ = upload(client, path)
    seen = fake(mock_ollama, {"response": "unexpected", "done": True})
    events = stream(client, "/api/document/" + new, paragraph_id=pid)
    assert events[-2]["entry"]["text"] == "saved" and not seen


def test_deleted_structure_rejects_late_position_after_reupload(client, tmp_path):
    path = make_pdf(tmp_path, [[(30, 80, "Content.")]])
    key, old = upload(client, path)
    assert client.delete("/api/document/" + key).status_code == 200
    _, fresh = upload(client, path)
    with pytest.raises(ValueError):
        old["storage"].visit(1, None)
    assert fresh["storage"].position(fresh["document_fingerprint"])["last_page"] is None


def test_corrupt_json_is_a_safe_error(client, tmp_path, mock_ollama):
    path = make_pdf(tmp_path, [[(30, 80, "Secret text.")]])
    key, doc = upload(client, path)
    url = "/api/document/" + key
    fake(mock_ollama, {"response": "ok", "done": True})
    assert stream(client, url, page=1)[-1]["type"] == "done"
    with doc["storage"].db.session(write=True) as session:
        session.execute(text("update translations set settings='SECRET_INVALID'"))
    response = client.get(url + "/page/1/paragraphs")
    assert response.status_code == 503 and "SECRET" not in response.text
