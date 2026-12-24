"""Measure a fixed synthetic example on local Ollama. Prints counters only."""
import asyncio
from dataclasses import asdict
import json

from services.ollama_service import GenerationUsage, stream_translate


async def measure():
    usage = GenerationUsage()
    async for _ in stream_translate("The quiet room filled with morning light.", usage=usage):
        pass
    if not usage.done:
        raise RuntimeError("Missing end of generation")
    print(json.dumps(asdict(usage), indent=2))


if __name__ == "__main__":
    asyncio.run(measure())
