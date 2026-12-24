"""Regression cases for concurrent readers and transient storage errors."""
import asyncio
from pathlib import Path

import pytest
from sqlalchemy import text

from db.engine import StorageError
from pdf_fixtures import make_pdf
from services.translation_repository import TranslationKey, Version
from test_paragraph_api import fake, rows, setup_book, stream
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


def test_restart_rechecks_revision_after_start_event(client, tmp_path, monkeypatch, mock_ollama):
    first, doc, second, other = open_twice(client, tmp_path)
    key = TranslationKey.for_paragraph(doc["paragraph_index"].page(1)[0], "fa")
    doc["translations"].save(key, Version("previous"), expected=0)
    manager = other["translation_manager"]
    translate = manager.translate

    async def concurrent_edit(*args, **kwargs):
        await asyncio.to_thread(doc["translations"].save, key, Version("manual", "edited"), expected=1)
        return await translate(*args, **kwargs)

    monkeypatch.setattr(manager, "translate", concurrent_edit)
    calls = fake(mock_ollama, {"response": "wrong", "done": True})
    result = stream(client, second, paragraph_id=key.paragraph_id, action="restart",
                    expected_revisions={key.paragraph_id: 1})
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
    events = stream(client, second, paragraph_id=p.paragraph_id, action="resume")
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
