import json

import httpx

TAGS = {"models": [{"name": "qwen3:4b-instruct"}]}


class _BrokenStream(httpx.AsyncByteStream):
    """Sends some lines, then the connection drops (Ollama crashed)."""

    def __init__(self, lines: list[dict]):
        self.lines = lines

    async def __aiter__(self):
        for line in self.lines:
            yield (json.dumps(line) + "\n").encode()
        raise httpx.ReadError("connection lost")

    async def aclose(self):
        pass


def _events(response) -> list[dict]:
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def _handler(generate_response):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json=TAGS)
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion"]})
        if request.url.path == "/api/generate":
            return generate_response()
        return httpx.Response(404)

    return handler


def _stream(client):
    return client.post(
        "/api/translate/stream",
        json={"text": "Hello world", "target_lang": "fa", "model": "qwen3:4b-instruct"},
    )


def test_stream_sends_tokens_then_done(client, mock_ollama):
    lines = [{"response": "سلام"}, {"response": " دنیا"}, {"response": "", "done": True}]
    body = "".join(json.dumps(line) + "\n" for line in lines)
    mock_ollama(_handler(lambda: httpx.Response(200, text=body)))

    response = _stream(client)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    assert _events(response) == [
        {"type": "token", "text": "سلام"},
        {"type": "token", "text": " دنیا"},
        {"type": "done"},
    ]


def test_stream_error_is_separate_event(client, mock_ollama):
    mock_ollama(
        _handler(lambda: httpx.Response(200, stream=_BrokenStream([{"response": "سلام"}])))
    )

    events = _events(_stream(client))

    assert events[0] == {"type": "token", "text": "سلام"}
    assert events[-1]["type"] == "error"
    assert events[-1]["message"]
    # the error text never arrives as a translation token
    assert all("خطا" not in e.get("text", "") for e in events if e["type"] == "token")
    assert {"type": "done"} not in events


def test_ollama_error_line_becomes_error_event(client, mock_ollama):
    body = json.dumps({"response": "سلام"}) + "\n" + json.dumps({"error": "out of memory"}) + "\n"
    mock_ollama(_handler(lambda: httpx.Response(200, text=body)))

    events = _events(_stream(client))

    assert events[-1]["type"] == "error"
    assert "out of memory" in events[-1]["message"]
