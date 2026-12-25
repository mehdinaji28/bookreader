"""Regression cases for concurrent readers and transient storage errors."""
import asyncio
from pathlib import Path

import pytest
from sqlalchemy import event, text

from db.engine import StorageError
from models.schemas import ParagraphRequest
from pdf_fixtures import make_pdf
from services.translation_repository import TranslationKey, Version
from test_document_storage import query
from test_paragraph_api import fake, page_revisions, rows, setup_book, stream
from test_paragraphs import upload


def open_twice(client, tmp_path):
    url, doc = setup_book(client, tmp_path)
    second_id, other = upload(client, Path(doc["path"]))
    return url, doc, "/api/document/" + second_id, other


def test_stale_restart_preserves_other_tab_edit(client, tmp_path, mock_ollama):
    first, doc, second, _ = open_twice(client, tmp_path)
    p = doc["paragraph_index"].page(1)[0]
    key = TranslationKey.for_paragraph(p, "fa")
    repo = doc["translations"]
    repo.transition(key, "queued", expected=0)
    repo.transition(key, "stopped", expected=1)
    stale = rows(client, second)[0]
    assert stale["state"] == "stopped" and not stale["text"]
    fake(mock_ollama, {"response": "auto", "done": True})
    stream(client, first, paragraph_id=p.paragraph_id, action="resume")
    edit = client.post(first + f"/paragraphs/{p.paragraph_id}/versions", json={
        "action": "edit", "text": "manual", "revision": rows(client, first)[0]["revision"]})
    assert edit.status_code == 200
    calls = fake(mock_ollama, {"response": "new", "done": True})
    for revisions in ({p.paragraph_id: stale["revision"]}, {}):
        events = stream(client, second, paragraph_id=p.paragraph_id, action="restart",
                        expected_revisions=revisions)
        assert events[-1]["type"] == "error" and events[-1]["message"]
        assert events[-1]["entry"]["text"] == "manual"
        assert not calls and rows(client, first)[0]["text"] == "manual"
    latest = rows(client, second)[0]
    events = stream(client, second, paragraph_id=p.paragraph_id, action="restart",
                    expected_revisions={p.paragraph_id: latest["revision"]})
    assert events[-1]["type"] == "done" and rows(client, first)[0]["text"] == "new"


@pytest.mark.parametrize("action", ["restart", "resume"])
def test_replacement_rechecks_revision_after_start_event(client, tmp_path, monkeypatch, mock_ollama, action):
    first, doc, second, other = open_twice(client, tmp_path)
    key = TranslationKey.for_paragraph(doc["paragraph_index"].page(1)[0], "fa")
    repo = doc["translations"]
    entry = repo.save(key, Version("previous"), expected=0)
    if action == "resume":
        entry = repo.transition(key, "queued", expected=entry.revision)
        entry = repo.transition(key, "stopped", expected=entry.revision)
    manager = other["translation_manager"]
    translate = manager.translate

    async def concurrent_edit(*args, **kwargs):
        await asyncio.to_thread(repo.save, key, Version("manual", "edited"), expected=entry.revision)
        return await translate(*args, **kwargs)

    monkeypatch.setattr(manager, "translate", concurrent_edit)
    calls = fake(mock_ollama, {"response": "wrong", "done": True})
    result = stream(client, second, paragraph_id=key.paragraph_id, action=action,
                    expected_revisions={key.paragraph_id: entry.revision})
    assert result[-1]["type"] == "error" and not calls
    assert rows(client, first)[0]["text"] == "manual"


def test_page_restart_checks_each_revision_before_generation(client, tmp_path, monkeypatch):
    first, doc, second, other = open_twice(client, tmp_path)
    ps = doc["paragraph_index"].page(1)
    keys = [TranslationKey.for_paragraph(p, "fa") for p in ps]
    for key in keys:
        doc["translations"].save(key, Version("previous"), expected=0)
    revisions = {r["paragraph_id"]: r["revision"] for r in rows(client, second)}
    calls = []

    async def generate(p, key, req):
        calls.append(key)
        if key == keys[0]:
            await asyncio.to_thread(doc["translations"].save, keys[1],
                                    Version("manual", "edited"), expected=1)
        return Version("generated")

    monkeypatch.setattr(other["paragraphs"], "_generate", generate)
    result = stream(client, second, page=1, action="restart", expected_revisions=revisions)
    assert result[-1]["type"] == "error" and calls == [keys[0]]
    assert [r["text"] for r in rows(client, first)] == ["generated", "manual"]


@pytest.mark.parametrize("failure", ["read", "event"])
def test_start_failure_releases_listener_and_allows_edit(client, tmp_path, monkeypatch, mock_ollama, failure):
    from services.paragraph_translation import Job
    url, doc = setup_book(client, tmp_path)
    pid = rows(client, url)[0]["paragraph_id"]
    repo = doc["translations"]
    real = repo.read
    reads = []

    def interrupted(key):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            reads.append("worker")
        else:
            reads.append("event loop")
        if failure == "read" and len(reads) == 2:
            raise StorageError()
        return real(key)

    send = Job.send

    def fail_start(job, name, **details):
        if name == "start":
            raise StorageError()
        return send(job, name, **details)

    with monkeypatch.context() as patch:
        patch.setattr(repo, "read", interrupted)
        if failure == "event":
            patch.setattr(Job, "send", fail_start)
        assert stream(client, url, paragraph_id=pid)[-1]["type"] == "error"
    assert not doc["paragraphs"].listeners
    assert "event loop" not in reads
    fake(mock_ollama, {"response": "original", "done": True})
    assert stream(client, url, paragraph_id=pid)[-1]["type"] == "done"
    path = url + f"/paragraphs/{pid}/versions"
    edit = client.post(path, json={"action": "edit", "text": "edit",
                                  "revision": rows(client, url)[0]["revision"]})
    assert edit.status_code == 200
    undo = client.post(path, json={"action": "undo", "revision": edit.json()["revision"]})
    assert undo.status_code == 200 and undo.json()["text"] == "original"


@pytest.mark.parametrize("state", ["queued", "translating"])
def test_retry_after_failed_error_transition(client, tmp_path, mock_ollama, state):
    url, doc, second, _ = open_twice(client, tmp_path)
    p = doc["paragraph_index"].page(1)[0]
    key = TranslationKey.for_paragraph(p, "fa")
    repo = doc["translations"]
    db = doc["storage"].db
    fake(mock_ollama, {"response": "result", "done": True})
    with db.session(write=True) as session:
        session.execute(text(f"create trigger failwrites before update on translations "
                             f"when OLD.state='{state}' begin select raise(abort,'test'); end"))
    assert stream(client, url, paragraph_id=p.paragraph_id)[-1]["type"] == "error"
    assert repo.read(key).state == state
    with db.session(write=True) as session:
        session.execute(text("drop trigger failwrites"))
    assert rows(client, second)[0]["state"] in {"stopped", "failed"}
    assert stream(client, second, paragraph_id=p.paragraph_id, action="resume")[-1]["type"] == "done"
    assert rows(client, url)[0]["text"] == "result"


def test_retry_orphan_with_saved_result_and_draft(client, tmp_path, monkeypatch):
    from services import ollama_service as ollama
    from services.paragraph_prompt import PROMPT_VERSION

    url, doc, second, _ = open_twice(client, tmp_path)
    p = doc["paragraph_index"].page(1)[0]
    key = TranslationKey.for_paragraph(p, "fa")
    repo = doc["translations"]
    repo.save(key, Version("previous", "edited"), expected=0)
    repo.transition(key, "queued", expected=1)
    repo.transition(key, "translating", expected=2)
    attempt = {"model": None, "options": ollama.generation_options(), "prompt": PROMPT_VERSION}
    repo.checkpoint(key, "part ", attempt, 3)
    prefixes = []

    async def generate(*args, usage, **kw):
        prefixes.append(args[5])
        assert (await asyncio.to_thread(repo.read, key)).current.text == "previous"
        yield "two"
        usage.finish({"done_reason": "stop"})

    monkeypatch.setattr(ollama, "stream_translate", generate)
    events = stream(client, second, paragraph_id=p.paragraph_id, action="resume",
                    expected_revisions=page_revisions(client, second))
    assert events[-1]["type"] == "done" and prefixes == ["part "]
    assert rows(client, url)[0]["text"] == "part two"


def test_two_readers_share_position_and_unique_page_progress(client, tmp_path):
    path = make_pdf(tmp_path, [[(30, 90, "One.")], [(30, 90, "Two.")]])
    readers = [upload(client, path) for _ in range(2)]
    urls = ["/api/document/" + key for key, _ in readers]
    for i in [0, 1, 1]:
        pid = rows(client, urls[i], i + 1)[0]["paragraph_id"]
        assert client.post(urls[i] + "/position", json={
            "page": i + 1, "paragraph_id": pid}).status_code == 200
    for url, (_, doc) in zip(urls, readers):
        rows(client, url, 1)
        info = client.get(url + "/info").json()
        assert (info["last_page"], info["last_paragraph_id"]) == (2, pid)
        assert info["reading_percent"] == doc["reader"].percent == 100
        assert doc["reader"].pages == {1, 2}
        assert doc["reader"].snapshot()["pages"] == [1, 2]


@pytest.mark.parametrize("stopped", [False, True])
def test_stale_resume_preserves_manual_edit(client, tmp_path, mock_ollama, monkeypatch, stopped):
    from services import ollama_service as ollama

    url, _, second, _ = open_twice(client, tmp_path)
    stale = rows(client, second)[0]
    pid = stale["paragraph_id"]
    fake(mock_ollama, {"response": "original", "done": True})
    stream(client, url, paragraph_id=pid)
    edit = client.post(f"{url}/paragraphs/{pid}/versions", json={
        "action": "edit", "text": "manual", "revision": rows(client, url)[0]["revision"]})
    assert edit.status_code == 200

    async def interrupted(*args, usage, **kwargs):
        usage.model = "qwen3:4b-instruct"
        yield "draft "
        if stopped:
            raise asyncio.CancelledError
        usage.finish({"done_reason": "length"})

    with monkeypatch.context() as patch:
        patch.setattr(ollama, "stream_translate", interrupted)
        events = stream(client, url, paragraph_id=pid, action="restart",
                        expected_revisions=page_revisions(client, url))
        assert events[-1]["type"] == ("stopped" if stopped else "error")
    saved = rows(client, url)[0]
    assert (saved["text"], saved["partial"]) == ("manual", "draft ")
    calls = fake(mock_ollama, {"response": "end", "done": True})
    for body in ({}, {"expected_revisions": {pid: stale["revision"]}}):
        result = stream(client, second, paragraph_id=pid, action="resume", **body)
        assert result[-1]["type"] == "error" and result[-1]["entry"]["text"] == "manual"
        assert not calls and rows(client, url)[0] == saved
    result = stream(client, second, paragraph_id=pid, action="resume",
                    expected_revisions=page_revisions(client, second))
    assert result[-1]["type"] == "done"
    assert rows(client, url)[0]["text"] == "draft end"


@pytest.mark.parametrize("existing", [False, True])
def test_upload_position_failure_rolls_back_registration(client, tmp_path, tmp_upload_dir, existing):
    import main
    from conftest import TEST_DOCS

    _, doc = setup_book(client, tmp_path)
    p = doc["paragraph_index"].page(1)[0]
    doc["translations"].save(TranslationKey.for_paragraph(p, "fa"), Version("mine", "edited"), expected=0)
    doc["reader"].visit(1, p.paragraph_id)
    path = Path(doc["path"]) if existing else TEST_DOCS / "sample.pdf"

    def snapshot():
        return (set(tmp_upload_dir.iterdir()), set(main.documents),
                query("select * from books order by id"), query("select * from structures order by id"),
                query("select * from uploads order by doc_id"))

    def fail_position(conn, cursor, statement, params, ctx, many):
        if "pages.visited" in statement and "count(" in statement:
            raise StorageError()

    before = snapshot()
    engine = doc["storage"].db.engine
    event.listen(engine, "before_cursor_execute", fail_position)
    try:
        response = client.post("/api/upload", files={"file": ("renamed.pdf", path.read_bytes())})
        assert response.status_code == 503 and "renamed.pdf" not in response.text
    finally:
        event.remove(engine, "before_cursor_execute", fail_position)
    assert snapshot() == before
    reopened, _ = upload(client, path, "renamed.pdf")
    if not existing:
        reopened, _ = upload(client, Path(doc["path"]))
    assert client.get(f"/api/document/{reopened}/info").json()["last_paragraph_id"] == p.paragraph_id
    assert rows(client, f"/api/document/{reopened}")[0]["text"] == "mine"


@pytest.mark.parametrize("column, value", [("settings", "1"), ("settings", '["ab"]'),
                                          ("settings", '[["name"]]'), ("cells", '[1]'),
                                          ("attempt", "[]"), ("attempt", '{"options":1}')])
def test_invalid_settings_shape_terminates_stream(client, tmp_path, mock_ollama, column, value):
    url, doc = setup_book(client, tmp_path)
    p = doc["paragraph_index"].page(1)[0]
    key = TranslationKey.for_paragraph(p, "fa")
    doc["translations"].save(key, Version("SECRET_RESULT"), expected=0)
    with doc["storage"].db.session(write=True) as session:
        session.execute(text(f"update translations set {column}=:value"), {"value": value})
    calls = fake(mock_ollama, {"response": "unexpected", "done": True})
    service = doc["paragraphs"]

    async def watch():
        req = ParagraphRequest(paragraph_id=p.paragraph_id, action="restart",
                               expected_revisions={p.paragraph_id: 1})
        return [event async for event in service.stream([p], req)]

    events = asyncio.run(asyncio.wait_for(watch(), timeout=2))
    assert [item["type"] for item in events] == ["job", "error"]
    assert events[-1]["message"] == str(StorageError()) and events[-1]["entry"] is None
    assert not calls and not service.jobs and not service.listeners
    response = client.get(url + "/page/1/paragraphs")
    assert response.status_code == 503 and "SECRET" not in response.text
    assert query("select text, revision from translations") == [("SECRET_RESULT", 1)]


def test_stream_reports_original_error_if_error_snapshot_fails(client, tmp_path, monkeypatch):
    _, doc = setup_book(client, tmp_path)
    service = doc["paragraphs"]
    p = doc["paragraph_index"].page(1)[0]

    def fail_read(key):
        raise StorageError()

    def fail_snapshot(key):
        raise TypeError("SECRET_DETAIL")

    monkeypatch.setattr(service.repo, "read", fail_read)
    monkeypatch.setattr(service, "entry", fail_snapshot)

    async def watch():
        return [event async for event in service.stream([p], ParagraphRequest(page=1))]

    events = asyncio.run(asyncio.wait_for(watch(), timeout=2))
    assert [item["type"] for item in events] == ["job", "error"]
    assert events[-1]["message"] == str(StorageError()) and events[-1]["entry"] is None
    assert not service.jobs and not service.listeners
