"""docs/ideas/model-warmup: load the model before the first translation needs it."""
import asyncio
import json

import httpx
import pytest

from services import ollama_service
from test_num_ctx import PERSIAN, _ollama

MODEL = "qwen3:4b-instruct"
OOM = "model requires more system memory (7.1 GiB) than is available (5.8 GiB)"


def _generate_bodies(seen):
    return [json.loads(r.content) for r in seen if r.url.path == "/api/generate"]


# ─── Task 1: warm up ─────────────────────────────────────────

def test_warm_loads_model_without_generating(client, mock_ollama):
    seen = mock_ollama(_ollama)

    response = client.post("/api/models/warm", json={"model": MODEL})

    assert response.status_code == 200
    assert response.json() == {"model": MODEL}
    # No prompt: Ollama only loads. The same num_ctx as a translation, so the
    # translation finds the model loaded the way it needs it.
    assert _generate_bodies(seen) == [{
        "model": MODEL,
        "stream": False,
        "keep_alive": "30m",
        "options": {"num_ctx": ollama_service.NUM_CTX},
    }]


def test_warm_without_model_uses_default(client, mock_ollama):
    seen = mock_ollama(_ollama)

    assert client.post("/api/models/warm", json={}).json() == {"model": MODEL}
    assert [b["model"] for b in _generate_bodies(seen)] == [MODEL]


def test_every_call_keeps_the_model_loaded_for_30_minutes(client, mock_ollama):
    seen = mock_ollama(_ollama)

    client.post("/api/translate", json={"text": "Hello"})
    client.post("/api/translate/stream", json={"text": "Hello"})
    client.post("/api/translate/refine", json={"original_text": "Hello", "current_translation": PERSIAN})
    client.post("/api/chat", json={"selected_text": "Hello", "question": "?"})

    assert [b["keep_alive"] for b in _generate_bodies(seen)] == ["30m"] * 4


def test_warm_waits_behind_the_users_work(mock_ollama):
    seen = mock_ollama(_ollama)

    async def run():
        async with ollama_service.model_queue.slot():
            warm = asyncio.create_task(ollama_service.warm_up(MODEL))
            chat = asyncio.create_task(ollama_service.chat_with_context("Hello", "?", model=MODEL))
            await asyncio.sleep(.05)
            assert _generate_bodies(seen) == []
        await asyncio.gather(warm, chat)

    asyncio.run(asyncio.wait_for(run(), 5))
    assert ["prompt" in b for b in _generate_bodies(seen)] == [True, False]


@pytest.mark.parametrize("gone, loads", [(True, 0), (False, 1)])
def test_warm_skips_a_request_abandoned_in_the_queue(mock_ollama, gone, loads):
    seen = mock_ollama(_ollama)

    async def disconnected():
        return gone

    asyncio.run(ollama_service.warm_up(MODEL, disconnected))

    assert len(_generate_bodies(seen)) == loads


def test_warm_stops_when_abandoned_while_loading(mock_ollama):
    loading, cancelled = [], []

    async def handler(request):
        if request.url.path == "/api/generate" and "prompt" not in json.loads(request.content):
            loading.append(1)
            try:
                await asyncio.Event().wait()  # a load that never ends by itself
            finally:
                cancelled.append(1)
        return _ollama(request)

    mock_ollama(handler)
    gone = False

    async def disconnected():
        return gone

    async def run():
        nonlocal gone
        warm = asyncio.create_task(ollama_service.warm_up(MODEL, disconnected))
        while not loading:
            await asyncio.sleep(.01)
        chat = asyncio.create_task(ollama_service.chat_with_context("Hello", "?", model=MODEL))
        await asyncio.sleep(.5)
        assert not chat.done() and not cancelled  # still wanted, so it keeps loading
        gone = True
        assert await asyncio.wait_for(chat, 2) == PERSIAN
        await warm
        assert cancelled == [1]

    asyncio.run(run())


def _down(request):
    raise httpx.ConnectError("connection refused", request=request)


def _slow(request):
    if request.url.path == "/api/generate":
        raise httpx.ReadTimeout("", request=request)
    return _ollama(request)


def _refuses(request):
    if request.url.path == "/api/generate":
        return httpx.Response(500, json={"error": OOM})
    return _ollama(request)


@pytest.mark.parametrize("handler, model, status, text", [
    (_ollama, "nope:1b", 400, "ollama pull nope:1b"),
    (_down, MODEL, 503, "ollama serve"),
    (_slow, MODEL, 504, "180"),
    (_refuses, MODEL, 500, OOM),
])
def test_warm_errors_are_clear(client, mock_ollama, handler, model, status, text):
    mock_ollama(handler)

    response = client.post("/api/models/warm", json={"model": model})

    assert response.status_code == status
    assert text in response.json()["detail"]
    # a failed warm-up gives its turn back
    assert not ollama_service.model_queue._busy


# ─── Task 3: what is in memory now ───────────────────────────

def _running(*names):
    def handler(request):
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": n, "size_vram": 1} for n in names]})
        return _ollama(request)
    return handler


@pytest.mark.parametrize("names", [[MODEL], []])
def test_loaded_models(client, mock_ollama, names):
    seen = mock_ollama(_running(*names))

    for _ in range(2):  # never cached: the model leaves the memory by itself
        response = client.get("/api/models/loaded")
        assert response.status_code == 200
        assert response.json() == {"loaded": names}
    assert [r.url.path for r in seen] == ["/api/ps"] * 2


def test_loaded_models_when_ollama_is_down(client, mock_ollama):
    mock_ollama(_down)

    response = client.get("/api/models/loaded")

    assert response.status_code == 503
    assert "ollama serve" in response.json()["detail"]
