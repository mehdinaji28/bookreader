"""Coverage and reading position are independent of the model queue."""
from dataclasses import replace

from services.paragraphs import Paragraph, Source
from services.translation_repository import MemoryRepository, TranslationKey, Version


def test_unique_translation_progress():
    from services.progress import translation_progress

    shared = Paragraph("doc", ("pdf", 1, 0), "ab cd",
                       (Source(1, 0, 0, 2), Source(2, 0, 0, 2)))
    next_p = replace(shared, anchor=("pdf", 2, 1), sources=(Source(2, 1, 4, 9),))
    last = replace(shared, anchor=("pdf", 2, 2), sources=(Source(2, 2, 11, 16),))
    code = replace(shared, kind="code", anchor=("pdf", 2, 3), sources=(Source(2, 3, 18, 23),))

    class Index:
        complete = True
        records = {p.paragraph_id: p for p in (shared, next_p, last, code)}

        @property
        def ids(self):
            return tuple(self.records)

        def get(self, paragraph_id):
            return self.records[paragraph_id]

    index = Index()
    versions = MemoryRepository()
    for p in (shared, next_p):
        key = TranslationKey.for_paragraph(p, "fa")
        saved = versions.save(key, Version("translation"), expected=0)
        versions.save(key, Version("edit", kind="edited"), expected=saved.revision)
    key = TranslationKey.for_paragraph(last, "fa")
    waiting = versions.transition(key, "queued", expected=0)
    versions.transition(key, "stopped", expected=waiting.revision)

    done, total, percent = translation_progress(index, versions, "fa")
    assert (done, total) == (2, 3)
    assert 66.6 < percent < 66.7
    assert translation_progress(index, versions, "de") == (0, 3, 0)
    index.complete = False
    assert translation_progress(index, versions, "fa")[2] is None
    index.complete = True
    index.records = {}
    assert translation_progress(index, versions, "fa") == (0, 0, None)


def test_library_contract(client, tmp_path):
    from services.progress import ReadingProgress
    from test_paragraphs import upload
    from pdf_fixtures import make_pdf

    path = make_pdf(tmp_path, [[(30, 120, f"Sample {n}.")] for n in range(4)])
    _, doc = upload(client, path)
    index = doc["paragraph_index"]
    reader = ReadingProgress(index)
    index.page(4)
    assert reader.percent == 0
    reader.visit(3, index.page(3)[0].paragraph_id)
    reader.visit(1)
    assert reader.percent == 50 and reader.last_page == 1
    state = reader.snapshot()
    _, reopened = upload(client, path)
    fresh = reopened["paragraph_index"]
    restored = ReadingProgress(fresh, state)
    assert restored.percent == 50 and restored.last_page == 1
    cursor = fresh.advance(1, 2)
    assert cursor == 3 and not fresh.complete
    assert fresh.advance(cursor, 2) is None
    assert fresh.complete and len(fresh.ids) == 4 and restored.percent == 50


def test_reading_position_is_separate_from_prefetch(client, tmp_path):
    from test_paragraphs import upload
    from pdf_fixtures import make_pdf

    path = make_pdf(tmp_path, [[(30, 90, "First.")], [(30, 90, "Second.")]])
    key, doc = upload(client, path)
    url = f"/api/document/{key}"
    row = client.get(url + "/page/1/paragraphs").json()["rows"][0]
    client.get(url + "/page/2/paragraphs")
    assert doc["reader"].percent == 0
    response = client.post(url + "/position", json={"page": 1, "paragraph_id": row["paragraph_id"]})
    assert response.status_code == 200
    assert doc["reader"].last_paragraph == row["paragraph_id"]
    assert doc["reader"].percent == 50
    assert client.post(url + "/position", json={"page": 2, "paragraph_id": row["paragraph_id"]}).status_code == 400


def test_position_survives_restart_without_prefetch(client, tmp_path):
    import main
    from test_paragraphs import upload
    from pdf_fixtures import make_pdf
    path = make_pdf(tmp_path, [[(30, 120, f"Sample {n}.")] for n in range(4)])
    key, doc = upload(client, path)
    url = f"/api/document/{key}"
    pid = doc["paragraph_index"].page(3)[0].paragraph_id
    for _ in range(2):
        assert client.post(url + "/position", json={"page": 3, "paragraph_id": pid}).status_code == 200
    client.get(url + "/page/4/paragraphs")
    main.documents.clear()
    response = client.post("/api/upload", files={"file": ("moved.pdf", path.read_bytes())}).json()
    assert (response["last_page"], response["last_paragraph_id"]) == (3, pid)
    assert main.documents[response["document_id"]]["reader"].percent == 25


def test_persistent_progress_is_unique_per_language(client, tmp_path):
    from services.progress import translation_progress
    from test_paragraph_api import setup_book
    from test_paragraphs import upload
    from pathlib import Path
    _, doc = setup_book(client, tmp_path)
    index, repo = doc["paragraph_index"], doc["translations"]
    for p in index.page(1):
        repo.save(TranslationKey.for_paragraph(p, "fa"), Version("ok"), expected=0)
    assert translation_progress(index, repo, "fa")[2] is None
    index.advance(1, 3)
    _, other = upload(client, Path(doc["path"]))
    fresh, saved = other["paragraph_index"], other["translations"]
    assert translation_progress(fresh, saved, "fa") == (2, 3, 200 / 3)
    assert translation_progress(fresh, saved, "de") == (0, 3, 0)
    assert not fresh.ids  # coverage did not extract or materialize all the pages
