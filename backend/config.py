"""Settings, read from backend/.env (copy .env.example to .env and edit it).

Values are read when they are used, not once at import, so tests can change
them with monkeypatch.setenv. A variable already set in the environment wins
over the one in .env.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

if not os.getenv("TRANSLATE_TESTING"):
    load_dotenv(Path(__file__).resolve().parent / ".env")


def ollama_base_url() -> str:
    """Where Ollama listens."""
    return os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")


def default_model() -> str:
    """The model used when the request names none, and preselected in the UI."""
    return os.getenv("DEFAULT_MODEL", "qwen3:4b-instruct")
