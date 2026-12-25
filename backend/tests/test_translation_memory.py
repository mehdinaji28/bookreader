import asyncio
from dataclasses import replace
from pathlib import Path

import pytest
import main
from models.schemas import ParagraphRequest
from services.translation_repository import TranslationKey, Version
from test_document_storage import query
from test_paragraphs import upload
from test_paragraph_api import setup_book, fake, stream, rows, page_revisions


def pair(client, tmp_path):
    url, doc = setup_book(client, tmp_path)
    _, other = upload(client, Path(doc["path"]), "renamed.pdf")
    p = doc["paragraph_index"].page(1)[0]
    return doc, other, TranslationKey.for_paragraph(p, "fa")


def test_latest_result_per_paragraph_language(client, tmp_path):
    doc, other, key = pair(client, tmp_path)
    repo = doc["translations"]
    for i, kind in enumerate(("raw", "refined", "edited")):
        repo.save(key, Version(kind, kind), expected=i)
    assert other["translations"].read(key).current == Version("edited", "edited")
    assert repo.read(replace(key, content_hash="changed")).current is None
    repo.save(replace(key, language="de"), Version("Text"), expected=0)
    assert query("select count(*) from translations") == [(2,)]


def test_two_sessions_cannot_overwrite_newer_edit(client, tmp_path):
    doc, other, key = pair(client, tmp_path)
    first, second = doc["translations"], other["translations"]
    rev = second.read(key).revision
    first.save(key, Version("mine", "edited"), expected=rev)
    with pytest.raises(ValueError):
        second.save(key, Version("late"), expected=rev)
    assert second.read(key).current.text == "mine"


def test_reopen_uses_saved_translation_without_model(client, tmp_path, mock_ollama):
    url, doc = setup_book(client, tmp_path)
    fake(mock_ollama, {"response": "ok", "done": True})
    assert stream(client, url, page=1)[-1]["type"] == "done"
    file = Path(doc["path"])
    doc["paragraphs"].close()
    main.documents.clear()
    main.app.state.db.close()
    calls = fake(mock_ollama, {"response": "wrong", "done": True})
    key, _ = upload(client, file, "new.pdf")
    url = f"/api/document/{key}"
    assert rows(client, url)[0]["text"] == "ok"
    for background in (True, False):
        assert stream(client, url, page=1, model="other", background=background)[-1]["type"] == "done"
    assert not calls


def test_two_uploads_share_one_generation(client, tmp_path, monkeypatch):
    doc, other, key = pair(client, tmp_path)
    a, b = [d["paragraphs"] for d in (doc, other)]
    p = a.index.page(1)[0]

    async def run():
        gate, entered = asyncio.Event(), asyncio.Event()
        calls = []

        async def generate(*args):
            calls.append(1)
            entered.set()
            await gate.wait()
            return Version("shared")

        async def watch(service):
            return [e["type"] async for e in service.stream([p], ParagraphRequest(page=1))]

        for service in (a, b):
            monkeypatch.setattr(service, "_generate", generate)
        first = asyncio.create_task(watch(a))
        await entered.wait()
        active = b.repo.read(key)
        assert active.state == "translating"
        second = asyncio.create_task(watch(b))
        while not b.jobs or not b.listeners.get(key) or not any(j in b.listeners[key] for j in b.jobs.values()):
            if second.done():
                pytest.fail("second request did not join")
            await asyncio.sleep(.001)
        assert b.repo.read(key).revision == active.revision
        a.stop(next(iter(a.jobs.values())))
        gate.set()
        assert (await first)[-1] == "stopped"
        assert (await second)[-1] == "done"
        assert calls == [1]

    asyncio.run(asyncio.wait_for(run(), 4))
    assert b.repo.read(key).current.text == "shared"


def test_manual_edit_survives_failed_replacement(client, tmp_path, mock_ollama):
    doc, other, key = pair(client, tmp_path)
    repo = doc["translations"]
    repo.save(key, Version("manual", "edited"), expected=0)
    url = "/api/document/" + next(iter(main.documents))
    fake(mock_ollama, {"response": "bad", "done": True, "done_reason": "length"})
    assert stream(client, url, paragraph_id=key.paragraph_id, action="restart",
                  expected_revisions=page_revisions(client, url))[-1]["type"] == "error"
    assert other["translations"].read(key).current.text == "manual"
    fake(mock_ollama, {"response": "good", "done": True})
    assert stream(client, url, paragraph_id=key.paragraph_id, action="restart",
                  expected_revisions=page_revisions(client, url))[-1]["type"] == "done"
    assert query("select text from translations") == [("good",)]


def test_undo_is_local_to_session_and_revision(client, tmp_path):
    doc, other, key = pair(client, tmp_path)
    a, b = doc["translations"], other["translations"]
    old = Version("old", cells=(("old",),))
    a.save(key, old, expected=0)
    a.save(key, Version("new"), expected=1)
    assert a.read(key).previous == old and b.read(key).previous is None
    assert a.undo(key, expected=2).current == old
    assert a.read(key).previous is None
    a.save(key, Version("next"), expected=3)
    b.save(key, Version("other"), expected=4)
    assert a.read(key).previous is None
    with pytest.raises(ValueError):
        a.undo(key, expected=4)
