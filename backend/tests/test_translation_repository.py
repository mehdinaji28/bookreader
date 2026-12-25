import asyncio
from dataclasses import replace

import pytest

from conftest import TEST_DOCS
from test_paragraphs import upload


def test_persistent_repository_contract(client):
    from services.translation_repository import TranslationKey, Version

    key, doc = upload(client, TEST_DOCS / "sample.docx")
    _, other = upload(client, TEST_DOCS / "sample.docx")
    paragraph = doc["paragraph_index"].page(1)[0]
    target = TranslationKey.for_paragraph(paragraph, "fa")
    doc["translations"].save(target, Version("first"), expected=0)
    assert other["translations"].read(target).current.text == "first"
    assert doc["translations"].read(replace(target, language="de")).current is None
    assert doc["translations"].read(replace(target, content_hash="changed")).current is None
    client.delete(f"/api/document/{key}")
    assert doc["translations"].read(target).current is None
    with pytest.raises(RuntimeError):
        doc["translations"].save(target, Version("late"), expected=0)

def test_memory_repository_contract():
    from services.translation_repository import MemoryRepository, TranslationKey, Version

    target = TranslationKey("first", "hash", "fa")
    repo = MemoryRepository(raw_limit=1)
    first = repo.save(target, Version("first"), expected=0)
    second = replace(target, paragraph_id="second")
    repo.save(second, Version("second"), expected=0)
    assert target not in repo._entries
    assert repo.read(target) == first
    with pytest.raises(ValueError):
        repo.save(target, Version("stale"), expected=0)
    repo.save(target, Version("edited", kind="edited"), expected=first.revision)
    repo.save(replace(target, language="en"), Version("third"), expected=0)
    assert repo.read(target).current.text == "edited"
    repo.close()


def test_session_keeps_translations_after_eviction(client, tmp_path):
    from pdf_fixtures import make_pdf
    from services.progress import translation_progress
    from services.translation_repository import TranslationKey, Version

    doc_id, doc = upload(client, make_pdf(tmp_path, [[(30, 80 + i * 60, f"Sample {i}.")
                                                     for i in range(3)]]))
    from services.translation_repository import MemoryRepository
    repo = MemoryRepository(raw_limit=2)
    index = doc["paragraph_index"]
    targets = [TranslationKey.for_paragraph(p, "fa") for p in index.page(1)]
    first = targets[0]
    original = Version("سلام", cells=(("سلام", "12%"),), settings=(("num_ctx", "8192"),))
    repo.save(first, original, expected=0)
    for key in targets[1:]:
        repo.save(key, Version("result"), expected=0)
    assert len(repo._raw) == 2 and first not in repo._entries
    assert translation_progress(index, repo, "fa") == (3, 3, 100)
    assert translation_progress(index, repo, "en") == (0, 3, 0)

    async def unexpected():
        pytest.fail("cache miss caused a duplicate model call")

    from services.translation_manager import TranslationManager
    assert asyncio.run(TranslationManager(repo).translate(first, unexpected)) == original
    assert client.delete(f"/api/document/{doc_id}").status_code == 200
    repo.close()
    assert repo.read(first).current is None


def test_translation_state_transitions():
    from services.translation_repository import MemoryRepository, TranslationKey, Version

    repo = MemoryRepository()
    key = TranslationKey("p", "hash", "fa")
    with pytest.raises(ValueError):
        repo.transition(key, "completed", expected=0)
    queued = repo.transition(key, "queued", expected=0)
    active = repo.transition(key, "translating", expected=queued.revision)
    original = repo.save(key, Version("raw", model="a"), expected=active.revision)
    edited = repo.save(key, Version("my text", kind="edited"), expected=original.revision)
    with pytest.raises(ValueError):
        repo.save(key, Version("late", model="b"), expected=active.revision)
    queued = repo.transition(key, "queued", expected=edited.revision)
    active = repo.transition(key, "translating", expected=queued.revision)
    failed = repo.transition(key, "failed", expected=active.revision)
    assert failed.current == edited.current and failed.previous == original.current
    assert repo.undo(key, expected=failed.revision).current == original.current
    with pytest.raises(ValueError):
        Version("  ")


def test_shared_job():
    from services.translation_manager import TranslationManager
    from services.translation_repository import MemoryRepository, TranslationKey, Version

    async def run():
        manager = TranslationManager(MemoryRepository())
        key = TranslationKey("p", "hash", "fa")
        calls = []
        gate = asyncio.Event()

        async def generate():
            calls.append(1)
            await gate.wait()
            return Version("result", model="model")

        one = asyncio.create_task(manager.translate(key, generate))
        two = asyncio.create_task(manager.translate(key, generate))
        await asyncio.sleep(0)
        one.cancel()
        with pytest.raises(asyncio.CancelledError):
            await one
        gate.set()
        result = await two
        assert result.text == "result"
        assert await manager.translate(key, generate) == result
        assert len(calls) == 1
        await manager.translate(key, generate, restart=True)
        assert len(calls) == 2

    asyncio.run(run())


def test_stop_and_retry_shared_job():
    from services.translation_manager import TranslationManager
    from services.translation_repository import MemoryRepository, TranslationKey, Version

    async def run():
        repo = MemoryRepository()
        manager = TranslationManager(repo)
        key = TranslationKey("p", "hash", "fa")
        started = asyncio.Event()

        async def wait():
            started.set()
            await asyncio.Event().wait()

        task = asyncio.create_task(manager.translate(key, wait))
        await started.wait()
        manager.cancel(key)
        with pytest.raises(asyncio.CancelledError):
            await task
        assert repo.read(key).state == "stopped"

        async def fail():
            raise RuntimeError("offline")

        with pytest.raises(RuntimeError):
            await manager.translate(key, fail)
        assert repo.read(key).state == "failed"
        result = await manager.translate(key, lambda: asyncio.sleep(0, result=Version("ok")))
        assert result.text == "ok"

    asyncio.run(run())


def test_late_answer_cannot_replace_manual_edit():
    from services.translation_manager import TranslationManager
    from services.translation_repository import MemoryRepository, TranslationKey, Version

    async def run():
        repo = MemoryRepository()
        manager = TranslationManager(repo)
        key = TranslationKey("p", "hash", "fa")
        started = asyncio.Event()
        release = asyncio.Event()

        async def generate():
            started.set()
            await release.wait()
            return Version("late")

        task = asyncio.create_task(manager.translate(key, generate))
        await started.wait()
        edited = Version("reader", kind="edited")
        repo.save(key, edited, expected=repo.read(key).revision)
        release.set()
        with pytest.raises(ValueError, match="Stale"):
            await task
        assert await manager.translate(key, generate) == edited

    asyncio.run(run())
