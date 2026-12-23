"""Task 6 of docs/ideas/redesign (✋ user): continue a stopped translation.

After Stop, the half-finished translation stays on screen. "Continue" sends it
back as `partial`, and the prompt must show it to the model and ask it to go on
from where it stopped, without repeating it. Without `partial` the prompt stays
exactly as it was.
"""
import json

import httpx

from services import ollama_service

TEXT = "Every translator knows the hour before dawn. A good translation does not announce itself."
PARTIAL = "هر مترجمی آن ساعتِ پیش از سپیده را می‌شناسد."
MODEL = "qwen3:4b-instruct"


def _ollama(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/tags":
        return httpx.Response(200, json={"models": [{"name": MODEL}]})
    if request.url.path == "/api/show":
        return httpx.Response(200, json={"capabilities": ["completion"]})
    if request.url.path == "/api/generate":
        lines = [{"response": " ترجمه‌ی خوب خودش را جار نمی‌زند."}, {"response": "", "done": True}]
        return httpx.Response(200, text="".join(json.dumps(l) + "\n" for l in lines))
    return httpx.Response(404)


def _prompt_sent(client, mock_ollama, **extra) -> str:
    seen = mock_ollama(_ollama)
    response = client.post(
        "/api/translate/stream",
        json={"text": TEXT, "target_lang": "fa", "model": MODEL, **extra},
    )
    assert response.status_code == 200
    bodies = [json.loads(r.content) for r in seen if r.url.path == "/api/generate"]
    assert len(bodies) == 1
    return bodies[0]["prompt"]


def test_stream_sends_partial_to_model(client, mock_ollama):
    prompt = _prompt_sent(client, mock_ollama, partial=PARTIAL)

    assert TEXT in prompt  # the model still sees the whole source page
    assert PARTIAL in prompt  # and the translation done so far
    assert "continue" in prompt.lower()  # with an instruction to go on from there


def test_prompt_unchanged_without_partial(client, mock_ollama):
    prompt = _prompt_sent(client, mock_ollama)

    expected = ollama_service._build_translation_prompt(
        TEXT, ollama_service.get_target_name("fa")
    )
    assert prompt == expected
