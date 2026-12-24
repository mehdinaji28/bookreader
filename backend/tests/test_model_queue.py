import asyncio
import pytest


def test_existing_routes_share_one_queue(client, mock_ollama, monkeypatch):
    from contextlib import asynccontextmanager
    from services.ollama_service import model_queue
    from test_num_ctx import _ollama

    calls = []
    original = model_queue.slot

    @asynccontextmanager
    async def record(background=False):
        async with original(background):
            calls.append(background)
            yield

    monkeypatch.setattr(model_queue, "slot", record)
    mock_ollama(_ollama)
    requests = [
        ("translate/stream", {"text": "Book", "background": True}),
        ("translate/stream", {"text": "Page"}),
        ("translate", {"text": "Paragraph"}),
        ("translate/refine", {"original_text": "Book", "current_translation": "Text"}),
        ("chat", {"selected_text": "Page", "question": "What?"}),
    ]
    for path, body in requests:
        assert client.post("/api/" + path, json=body).status_code == 200
    assert calls == [True, False, False, False, False]


def test_model_queue_priority():
    from services.model_queue import ModelQueue

    async def run():
        queue = ModelQueue()
        order = []
        active = 0

        async def job(name, background):
            nonlocal active
            async with queue.slot(background):
                active += 1
                assert active == 1
                order.append(name)
                await asyncio.sleep(0)
                active -= 1

        async with queue.slot():
            jobs = [asyncio.create_task(job(name, bg)) for name, bg in [
                ("preload", True), ("skip", False), ("chat", False), ("read", False)]]
            await asyncio.sleep(0)
            jobs[1].cancel()
            with pytest.raises(asyncio.CancelledError):
                await jobs[1]
        await asyncio.gather(jobs[0], *jobs[2:])
        assert order == ["chat", "read", "preload"]
        with pytest.raises(RuntimeError):
            async with queue.slot():
                raise RuntimeError("failure")
        await job("retry", False)
        assert order[-1] == "retry"

    asyncio.run(asyncio.wait_for(run(), 2))
