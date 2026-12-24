"""Shared test fixtures.

- Every test gets a temporary upload folder, so no test touches the real books in
  `uploads/` or `backend/uploads/`.
- `mock_ollama` replaces the HTTP client in `ollama_service`, so no test calls the
  real Ollama.
"""
import os
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

os.environ["TRANSLATE_TESTING"] = "1"

import main
from services import ollama_service

TEST_DOCS = Path(__file__).resolve().parents[2] / "test_docs"


@pytest.fixture(autouse=True)
def tmp_upload_dir(tmp_path, monkeypatch):
    """Point uploads at a temporary folder and start with no documents in memory."""
    monkeypatch.setenv("TRANSLATE_TEST_ROOT", str(tmp_path))
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "memory.sqlite3")

    async def offline(*args, **kwargs):
        pytest.fail("Tests must inject MockTransport")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", offline)
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    monkeypatch.setattr(main, "UPLOAD_DIR", upload_dir)
    monkeypatch.setattr(main, "documents", {})
    return upload_dir


@pytest.fixture(autouse=True)
def fixed_settings(monkeypatch):
    """Known settings, so tests never depend on the user's backend/.env."""
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("DEFAULT_MODEL", "qwen3:4b-instruct")


@pytest.fixture(autouse=True)
def fresh_ollama_caches(monkeypatch):
    """Each test starts without cached model lists or capabilities."""
    monkeypatch.setattr(ollama_service, "_models_cache", None)
    monkeypatch.setattr(ollama_service, "_thinking_support_cache", {})


@pytest.fixture
def client():
    with TestClient(main.app) as active:
        yield active


@pytest.fixture
def mock_ollama(monkeypatch):
    """Fake Ollama.

    Call it with a handler `(httpx.Request) -> httpx.Response`. Every request the
    service sends is recorded in the returned list.

        requests = mock_ollama(lambda req: httpx.Response(200, json={...}))
    """
    real = httpx.AsyncClient  # keep the real class first, or the lambda calls itself

    def install(handler):
        seen: list[httpx.Request] = []

        def recording_handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return handler(request)

        transport = httpx.MockTransport(recording_handler)
        monkeypatch.setattr(
            ollama_service.httpx,
            "AsyncClient",
            lambda **kw: real(transport=transport, **kw),
        )
        return seen

    return install
