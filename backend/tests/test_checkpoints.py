import asyncio
import pytest
import main

from services import ollama_service as ollama, paragraph_translation as service
from services.translation_repository import TranslationKey, Version
from test_paragraph_api import setup_book, fake, stream, rows


def test_checkpoint_is_throttled_and_flushed_on_stop(client, tmp_path, monkeypatch):
    url, doc = setup_book(client, tmp_path)
    clock = [0]
    monkeypatch.setattr(service, "monotonic", lambda: clock[0])
    calls = []
    repo = doc["translations"]
    real = repo.checkpoint

    def track(*args):
        calls.append(args[1])
        real(*args)

    monkeypatch.setattr(repo, "checkpoint", track)

    async def generate(*args, **kwargs):
        for i in range(100):
            clock[0] = 2 if i >= 50 else 0
            yield "a "
        raise asyncio.CancelledError

    monkeypatch.setattr(ollama, "stream_translate", generate)
    assert stream(client, url, page=1)[-1]["type"] == "stopped"
    assert calls == ["a " * 51, "a " * 100]
    assert rows(client, url)[0]["partial"] == calls[-1]


def test_restart_recovers_only_compatible_draft(client, tmp_path, mock_ollama, monkeypatch):
    url, doc = setup_book(client, tmp_path)
    pid = rows(client, url)[0]["paragraph_id"]
    fake(mock_ollama, {"response": "part "})
    stream(client, url, paragraph_id=pid)
    key = TranslationKey.for_paragraph(doc["paragraph_index"].get(pid), "fa")
    repo = doc["translations"]
    draft = repo.read(key)
    assert draft.partial == "part " and draft.attempt["model"] == "qwen3:4b-instruct"
    repo.transition(key, "queued", expected=draft.revision)
    main.app.state.db.recover()
    assert repo.read(key).state == "stopped"
    calls = fake(mock_ollama, {"response": "end", "done": True})
    with monkeypatch.context() as patch:
        patch.setattr(service, "PROMPT_VERSION", "next")
        assert stream(client, url, paragraph_id=pid, action="resume")[-1]["type"] == "error"
        assert not calls
    assert stream(client, url, paragraph_id=pid, action="resume")[-1]["type"] == "done"
    result = repo.read(key)
    assert result.current.text == "part end" and not result.partial and result.attempt is None


def test_atomic_publish_and_invalid_table_retry(client, tmp_path):
    from sqlalchemy import text
    from db.engine import StorageError
    _, doc = setup_book(client, tmp_path)
    repo = doc["translations"]
    key = TranslationKey.for_paragraph(doc["paragraph_index"].page(1)[0], "fa")
    old = Version("old", cells=(("old",),))
    repo.save(key, old, expected=0)
    repo.transition(key, "queued", expected=1)
    repo.transition(key, "translating", expected=2)
    repo.checkpoint(key, "draft", {}, 3)
    with doc["storage"].db.session(write=True) as session:
        session.execute(text("create trigger fail before update on translations "
                             "begin select raise(abort,'test'); end"))
    with pytest.raises(StorageError):
        repo.save(key, Version("new"), expected=3)
    assert repo.read(key).current == old and repo.read(key).partial == "draft"
    with doc["storage"].db.session(write=True) as session:
        session.execute(text("drop trigger fail"))
    new = Version("new", cells=(("new",),))
    repo.save(key, new, expected=3)
    assert repo.read(key).current == new and not repo.read(key).partial
