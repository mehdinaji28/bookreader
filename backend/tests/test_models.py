import asyncio
import json

import httpx

from services import ollama_service

INSTALLED = ["qwen3:4b-instruct", "llama3:latest"]


def _ollama(models=INSTALLED, generated="سلام دنیا، این یک ترجمه است."):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": m} for m in models]})
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion"]})
        if request.url.path == "/api/generate":
            return httpx.Response(200, json={"response": generated})
        return httpx.Response(404)

    return handler


def _ollama_down(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused", request=request)


def _generate_bodies(seen):
    return [json.loads(r.content) for r in seen if r.url.path == "/api/generate"]


def test_unknown_model_returns_400(client, mock_ollama):
    seen = mock_ollama(_ollama())

    response = client.post("/api/translate", json={"text": "Hello", "model": "qwen3"})

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "qwen3" in detail
    assert "ollama pull qwen3" in detail
    assert _generate_bodies(seen) == []  # no other model was used instead


def test_unknown_model_stream_returns_400(client, mock_ollama):
    seen = mock_ollama(_ollama())

    response = client.post(
        "/api/translate/stream", json={"text": "Hello", "model": "gemma4:latest"}
    )

    assert response.status_code == 400
    assert "ollama pull gemma4:latest" in response.json()["detail"]
    assert _generate_bodies(seen) == []


def test_unknown_model_chat_and_refine_return_400(client, mock_ollama):
    mock_ollama(_ollama())

    chat = client.post(
        "/api/chat", json={"selected_text": "a", "question": "b", "model": "nope:1b"}
    )
    refine = client.post(
        "/api/translate/refine",
        json={"original_text": "a", "current_translation": "b", "model": "nope:1b"},
    )

    assert chat.status_code == 400
    assert refine.status_code == 400


def test_ollama_down_returns_503(client, mock_ollama):
    mock_ollama(_ollama_down)

    models = client.get("/api/models")
    translate = client.post("/api/translate", json={"text": "Hello", "model": "x"})

    assert models.status_code == 503
    assert "Ollama" in models.json()["detail"]
    assert translate.status_code == 503


def test_exact_model_is_used(client, mock_ollama):
    seen = mock_ollama(_ollama())

    response = client.post("/api/translate", json={"text": "Hello", "model": "llama3"})

    assert response.status_code == 200
    assert [b["model"] for b in _generate_bodies(seen)] == ["llama3:latest"]


def test_model_list_is_cached(mock_ollama):
    seen = mock_ollama(_ollama())

    async def twice():
        return await ollama_service.list_models(), await ollama_service.list_models()

    first, second = asyncio.run(twice())

    assert first == second == INSTALLED
    assert len([r for r in seen if r.url.path == "/api/tags"]) == 1


def test_models_endpoint_reports_default(client, mock_ollama, monkeypatch):
    monkeypatch.setenv("DEFAULT_MODEL", "llama3:latest")
    mock_ollama(_ollama())

    response = client.get("/api/models")

    assert response.status_code == 200
    assert response.json() == {"models": INSTALLED, "default": "llama3:latest"}


def test_ollama_address_comes_from_settings(client, mock_ollama, monkeypatch):
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama.test:9999")
    seen = mock_ollama(_ollama())

    client.get("/api/models")

    assert str(seen[0].url) == "http://ollama.test:9999/api/tags"


def test_request_without_model_uses_default(client, mock_ollama, monkeypatch):
    monkeypatch.setenv("DEFAULT_MODEL", "qwen3:4b-instruct")
    seen = mock_ollama(_ollama())

    response = client.post("/api/translate", json={"text": "Hello"})

    assert response.status_code == 200
    assert [b["model"] for b in _generate_bodies(seen)] == ["qwen3:4b-instruct"]


def test_newly_pulled_model_found_without_waiting(client, mock_ollama):
    tags_answers = [["llama3:latest"], ["llama3:latest", "qwen3:4b-instruct"]]
    calls = {"tags": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            models = tags_answers[min(calls["tags"], 1)]
            calls["tags"] += 1
            return httpx.Response(200, json={"models": [{"name": m} for m in models]})
        return _ollama()(request)

    mock_ollama(handler)
    client.get("/api/models")  # the list is cached now, without the new model
    # ... the user runs `ollama pull qwen3:4b-instruct` and tries again

    response = client.post("/api/translate", json={"text": "Hello", "model": "qwen3:4b-instruct"})

    assert response.status_code == 200
    assert calls["tags"] == 2


OOM = "model requires more system memory (7.1 GiB) than is available (5.8 GiB)"


def _ollama_refuses(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/generate":
        return httpx.Response(500, json={"error": OOM})
    return _ollama()(request)


def test_ollama_error_body_is_shown(client, mock_ollama):
    mock_ollama(_ollama_refuses)
    model = "qwen3:4b-instruct"

    responses = [
        client.post("/api/translate", json={"text": "Hello", "model": model}),
        client.post(
            "/api/translate/refine",
            json={"original_text": "Hello", "current_translation": "سلام", "model": model},
        ),
        client.post("/api/chat", json={"selected_text": "a", "question": "b", "model": model}),
    ]

    for response in responses:
        assert response.status_code == 500
        assert OOM in response.json()["detail"]


def test_ollama_error_body_in_stream(client, mock_ollama):
    mock_ollama(_ollama_refuses)

    response = client.post(
        "/api/translate/stream", json={"text": "Hello", "model": "qwen3:4b-instruct"}
    )
    events = [json.loads(line) for line in response.text.splitlines() if line.strip()]

    assert events[-1]["type"] == "error"
    assert OOM in events[-1]["message"]
