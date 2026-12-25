from pathlib import Path

import main
import pytest
from fastapi.testclient import TestClient
from conftest import TEST_DOCS
from test_epub import _make_epub, _chapter
from test_paragraph_api import rows
from test_paragraphs import upload
from services.translation_repository import TranslationKey, Version
from test_document_storage import query


@pytest.mark.parametrize("ext", ["pdf", "docx", "epub"])
def test_library_open_without_upload(tmp_path, ext, tmp_upload_dir):
    path = TEST_DOCS / ("sample." + ext)
    if ext == "epub":
        chapter = _chapter("Title", ["Sentence."])
        path = tmp_path / "source.epub"
        _make_epub(path, [chapter], [chapter])
    with TestClient(main.app) as c:
        key, doc = upload(c, path)
        p = doc["paragraph_index"].page(1)[0]
        doc["reader"].visit(1, p.paragraph_id)
        doc["translations"].save(TranslationKey.for_paragraph(p, "fa"), Version("saved"), expected=0)
        upload(c, TEST_DOCS / "sample-2pages.pdf")
    with TestClient(main.app) as c:
        info = c.post(f"/api/library/{key}/open").json()
        assert info["last_paragraph_id"] == p.paragraph_id
        assert rows(c, "/api/document/" + info["document_id"])[0]["text"] == "saved"
        assert c.get("/api/library").json()[0]["document_id"] == key
        assert query("select count(*) from uploads") == [(2,)]
        assert len(list(tmp_upload_dir.iterdir())) == 2


def test_library_two_readers_release_independently(client):
    key, _ = upload(client, TEST_DOCS / "sample.pdf")
    a, b = [client.post(f"/api/library/{key}/open").json()["document_id"] for _ in range(2)]
    assert len({key, a, b}) == 3
    client.post(f"/api/document/{a}/release")
    assert rows(client, "/api/document/" + b)
    assert client.delete("/api/document/" + b).is_success
    assert not main.documents


def test_library_recover_missing_copy(client, tmp_upload_dir):
    path = TEST_DOCS / "sample.pdf"
    key, first = upload(client, path)
    _, second = upload(client, path)
    first["reader"].visit(1, None)
    Path(first["path"]).unlink()
    url = f"/api/library/{key}/open"
    assert client.post(url).is_success
    Path(second["path"]).write_bytes(b"changed")
    before = client.get("/api/library").json()
    assert client.post(url).status_code == 410

    def recover(source):
        return client.post("/api/upload?recover=" + key, files={"file": ("new.pdf", source.read_bytes())})

    assert recover(TEST_DOCS / "sample-2pages.pdf").status_code == 409
    assert client.get("/api/library").json() == before
    assert len(list(tmp_upload_dir.iterdir())) == 1
    assert recover(path).json()["last_page"] == 1
    assert len(client.get("/api/library").json()) == 1
