import asyncio
import json

import httpx

from services import ollama_service
from test_stream import _handler


def test_ollama_usage_metadata(mock_ollama):
    lines = [{"response": "hello"}, {"response": "!", "done": True,
             "prompt_eval_count": 21, "eval_count": 2, "load_duration": 1024,
             "done_reason": "stop"}]
    mock_ollama(_handler(lambda: httpx.Response(200, text="\n".join(map(json.dumps, lines)))))

    async def run():
        usage = ollama_service.GenerationUsage()
        parts = [part async for part in ollama_service.stream_translate("test", usage=usage)]
        assert "".join(parts) == "hello!"
        assert usage.prompt_tokens == 21 and usage.output_tokens == 2
        assert usage.load_ns == 1024 and usage.total_ns is None
        assert usage.done_reason == "stop" and usage.model == "qwen3:4b-instruct"
        assert usage.first_token_ns is not None

    asyncio.run(run())
