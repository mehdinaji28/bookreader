import json

import httpx

MODEL = "qwen3:4b-instruct"


def _slow_ollama(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/tags":
        return httpx.Response(200, json={"models": [{"name": MODEL}]})
    if request.url.path == "/api/show":
        return httpx.Response(200, json={"capabilities": ["completion"]})
    raise httpx.ReadTimeout("", request=request)  # httpx timeouts often have no text


def test_timeout_returns_504_with_message(client, mock_ollama):
    mock_ollama(_slow_ollama)

    responses = [
        client.post("/api/translate", json={"text": "Hello", "model": MODEL}),
        client.post(
            "/api/translate/refine",
            json={"original_text": "Hello", "current_translation": "سلام", "model": MODEL},
        ),
        client.post("/api/chat", json={"selected_text": "Hello", "question": "?", "model": MODEL}),
    ]

    for response in responses:
        assert response.status_code == 504
        detail = response.json()["detail"]
        assert "Ollama" in detail
        assert "180" in detail  # says how long it waited


def test_stream_timeout_is_error_event_with_message(client, mock_ollama):
    mock_ollama(_slow_ollama)

    response = client.post("/api/translate/stream", json={"text": "Hello", "model": MODEL})
    events = [json.loads(line) for line in response.text.splitlines() if line.strip()]

    assert events[-1]["type"] == "error"
    assert "Ollama" in events[-1]["message"]
    assert "240" in events[-1]["message"]
