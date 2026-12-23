"""Task 1 of docs/fixes/review-1: every call to Ollama sends options.num_ctx.

Without num_ctx Ollama uses its own small default and silently cuts the start
of a long prompt. This test checks that all four calls (translate, stream,
refine, chat) send the same NUM_CTX from ollama_service.
"""
import json

import httpx

from services import ollama_service

PERSIAN = "این یک ترجمه‌ی آزمایشی و کاملاً فارسی است."


def _ollama(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/tags":
        return httpx.Response(200, json={"models": [{"name": "qwen3:4b-instruct"}]})
    if request.url.path == "/api/show":
        return httpx.Response(200, json={"capabilities": ["completion"]})
    if request.url.path == "/api/generate":
        if json.loads(request.content).get("stream"):
            lines = [{"response": PERSIAN}, {"response": "", "done": True}]
            return httpx.Response(200, text="".join(json.dumps(l) + "\n" for l in lines))
        return httpx.Response(200, json={"response": PERSIAN})
    return httpx.Response(404)


def test_num_ctx_sent_on_every_call(client, mock_ollama):
    assert hasattr(ollama_service, "NUM_CTX"), "define NUM_CTX in ollama_service.py"
    assert isinstance(ollama_service.NUM_CTX, int)
    seen = mock_ollama(_ollama)
    model = "qwen3:4b-instruct"

    client.post("/api/translate", json={"text": "Hello", "model": model})
    client.post("/api/translate/stream", json={"text": "Hello", "model": model})
    client.post(
        "/api/translate/refine",
        json={"original_text": "Hello", "current_translation": PERSIAN, "model": model},
    )
    client.post("/api/chat", json={"selected_text": "Hello", "question": "?", "model": model})

    bodies = [json.loads(r.content) for r in seen if r.url.path == "/api/generate"]
    assert len(bodies) == 4  # translate, stream, refine, chat
    assert [b["options"].get("num_ctx") for b in bodies] == [ollama_service.NUM_CTX] * 4
