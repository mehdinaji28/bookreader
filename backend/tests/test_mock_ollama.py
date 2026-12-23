import asyncio

import httpx

from services import ollama_service


def test_mock_ollama_answers_instead_of_real_server(mock_ollama):
    seen = mock_ollama(
        lambda req: httpx.Response(200, json={"models": [{"name": "fake:1b"}]})
    )

    models = asyncio.run(ollama_service.list_models())

    assert models == ["fake:1b"]
    assert len(seen) == 1
    assert seen[0].url.path == "/api/tags"
