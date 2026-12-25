import asyncio
import json

import httpx
import pytest

from pdf_fixtures import make_pdf
from test_paragraphs import upload
from test_stream import _handler


def test_context_excludes_target():
    from services.paragraph_prompt import select_context
    from services.paragraphs import Paragraph, Source

    def make(n, text):
        return Paragraph("doc", ("docx", n), text, (Source(1, n, 0, len(text)),))

    a, b, c = make(0, "abcd"), make(1, "A long enough target. " * 4), make(2, "wxyz")
    assert select_context(b, (a, c), 2) == ("cd", "wx")
    assert select_context(b, (None, b)) == ("", "")
    assert select_context(b, (a, None), 0) == ("", "")


def test_short_target_gets_no_context():
    """A small model translates the neighbours too when the target is only a few words."""
    from services.paragraph_prompt import select_context
    from services.paragraphs import Paragraph, Source

    def make(n, text):
        return Paragraph("doc", ("docx", n), text, (Source(1, n, 0, len(text)),), "heading")

    before, after = make(0, "The paragraph before."), make(2, "The paragraph after.")
    assert select_context(make(1, "Results"), (before, after)) == ("", "")
    assert select_context(make(1, "R" * 80), (before, after)) == (before.text, after.text)


def test_paragraph_prompt_contract():
    from services.paragraph_prompt import build_paragraph_prompt
    prompt = build_paragraph_prompt("TARGET.", "fa", ("BEFORE", "AFTER"), "DRAFT")
    assert "Persian" in prompt
    assert all(prompt.count(t) == 1 for t in ("TARGET.", "BEFORE", "AFTER", "DRAFT"))
    assert "continuation" in prompt.lower()
    assert "continuation" not in build_paragraph_prompt("Hello", "en").lower()


def setup_book(client, tmp_path):
    pages = [[(40, 100, "First."), (40, 740, "A story about")],
             [(40, 100, "two people."), (40, 280, "Third.")], []]
    key, doc = upload(client, make_pdf(tmp_path, pages))
    return f"/api/document/{key}", doc


def rows(client, url, n=1):
    response = client.get(f"{url}/page/{n}/paragraphs")
    assert response.status_code == 200, response.text
    return response.json()["rows"]


def page_revisions(client, url, n=1):
    return {r["paragraph_id"]: r["revision"] for r in rows(client, url, n)}


def stream(client, url, **body):
    response = client.post(url + "/translate/stream", json=body)
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.text.splitlines()]


def fake(mock_ollama, *messages):
    def generate():
        return httpx.Response(200, text="\n".join(map(json.dumps, messages)))
    return mock_ollama(_handler(generate))


def test_translate_whole_paragraph(client, tmp_path, mock_ollama, monkeypatch):
    from services import paragraph_prompt
    monkeypatch.setattr(paragraph_prompt, "MIN_CONTEXT_TARGET", 0)  # The sample sentences are short.
    url, doc = setup_book(client, tmp_path)
    seen = fake(mock_ollama, {"response": "complete", "done": True})
    p = rows(client, url, 2)[0]
    assert p["source"] == "two people." and p["pages"] == [1, 2]
    assert p["paragraph_id"] == rows(client, url)[1]["paragraph_id"]
    for _ in range(2):
        events = stream(client, url, paragraph_id=p["paragraph_id"])
        assert events[-1]["type"] == "done"
        assert events[-2]["entry"]["text"] == "complete"
    assert stream(client, url, page=3)[-1]["type"] == "done"
    calls = [json.loads(r.content) for r in seen if r.url.path == "/api/generate"]
    assert len(calls) == 1
    assert calls[0]["prompt"].count("A story about two people.") == 1
    assert "First." in calls[0]["prompt"] and "Third." in calls[0]["prompt"]


def test_paragraph_stream_api(client, tmp_path, mock_ollama):
    url, _ = setup_book(client, tmp_path)
    fake(mock_ollama, {"response": "text"}, {"done": True, "done_reason": "stop"})
    assert client.post(url + "/translate/stream", json={"paragraph_id": "foreign"}).status_code == 404
    assert client.post(url + "/translate/stream", json={}).status_code == 422
    events = stream(client, url, page=1)
    assert len({e["job_id"] for e in events}) == 1
    assert len({e["paragraph_id"] for e in events if e["type"] == "token"}) == 2
    assert events[-1]["type"] == "done"


@pytest.mark.parametrize("final", [{"done": True, "done_reason": "length"}, {},
                                   {"error": "failed"}, {"done": True, "response": " "}])
def test_truncated_generation(client, tmp_path, mock_ollama, final):
    url, _ = setup_book(client, tmp_path)
    fake(mock_ollama, {"response": "" if "response" in final else "part"}, final)
    events = stream(client, url, page=1)
    assert events[-1]["type"] == "error"
    assert rows(client, url)[0]["text"] == ""
    assert not any(e["type"] == "done" for e in events)


def test_shared_paragraph_versions(client, tmp_path, mock_ollama):
    url, _ = setup_book(client, tmp_path)
    fake(mock_ollama, {"response": "raw", "done": True})
    stream(client, url, page=1)
    row = rows(client, url)[1]
    path = url + "/paragraphs/" + row["paragraph_id"] + "/versions"
    edit = {"action": "edit", "revision": row["revision"], "text": "a\n\nb"}
    assert client.post(path, json=edit).status_code == 200
    assert client.post(path, json=edit).status_code == 409
    updated = rows(client, url, 2)[0]
    assert updated["text"] == "a\n\nb"
    response = client.post(path, json={"action": "undo", "revision": updated["revision"]})
    assert response.json()["text"] == "raw"
    fake(mock_ollama, {"response": "polished", "done": True})
    response = client.post(path, json={"action": "refine", "revision": response.json()["revision"]})
    assert response.json()["text"] == "polished"


@pytest.mark.parametrize("partial,safe,continuation,expected", [
    ("Auto", "", "Automatic", "Automatic"),
    ("The Auto", "The ", "Automatic.", "The Automatic."),
    ("او می‌نو", "او ", "می‌نویسد.", "او می‌نویسد."),
    ("first ", "first ", "last", "first last"),
    ("Hello, wor", "Hello, ", "Hello, world!", "Hello, world!"),
    ("The test suc", "The test ", " The\ntest  succeeded.", "The test succeeded."),
    ("او هم می‌نو", "او هم ", "\nاو  هم\nمی‌نویسد.", "او هم می‌نویسد."),
])
def test_resume_at_word_boundary(client, tmp_path, monkeypatch, partial, safe, continuation, expected):
    from services import ollama_service
    url, doc = setup_book(client, tmp_path)
    p = doc["paragraph_index"].page(1)[0]
    checkpoints = []

    async def generate(text, lang, model, left, right, prefix, **opts):
        checkpoints.append(prefix)
        if len(checkpoints) == 1:
            yield partial
            raise asyncio.CancelledError
        yield continuation
        opts["usage"].finish({"done_reason": "stop"})

    monkeypatch.setattr(ollama_service, "stream_translate", generate)
    assert stream(client, url, paragraph_id=p.paragraph_id)[-1]["type"] == "stopped"
    events = stream(client, url, paragraph_id=p.paragraph_id, action="resume")
    assert checkpoints == ["", safe]
    assert events[-2]["entry"]["text"] == expected


@pytest.mark.parametrize("echo", ["The test  ", "\nThe  test\n"])
@pytest.mark.parametrize("previous", ["", "saved"])
def test_resume_echo_only(client, tmp_path, mock_ollama, echo, previous):
    url, _ = setup_book(client, tmp_path)
    pid = rows(client, url)[0]["paragraph_id"]
    if previous:
        fake(mock_ollama, {"response": previous, "done": True})
        stream(client, url, paragraph_id=pid)
    fake(mock_ollama, {"response": "The test suc"}, {"done": True, "done_reason": "length"})
    assert stream(client, url, paragraph_id=pid, action="restart",
                  expected_revisions=page_revisions(client, url))[-1]["type"] == "error"
    fake(mock_ollama, {"response": echo[:4]}, {"response": echo[4:], "done": True})
    events = stream(client, url, paragraph_id=pid, action="resume",
                    expected_revisions=page_revisions(client, url))
    assert any(e["type"] == "start" for e in events)
    assert events[-1]["type"] == "error"
    assert not any(e["type"] in {"token", "paragraph_done"} for e in events)
    row = rows(client, url)[0]
    assert row["partial"] == "The test suc" and row["text"] == previous
    assert row["state"] != "completed"


def test_resume_checkpoint(client, tmp_path, mock_ollama):
    url, _ = setup_book(client, tmp_path)
    answers = iter([{"response": "first", "done": True}, {"response": "half "},
                    {"response": "rest", "done": True}])
    seen = mock_ollama(_handler(lambda: httpx.Response(200, json=next(answers))))
    assert stream(client, url, page=1)[-1]["type"] == "error"
    assert stream(client, url, page=1, action="resume")[-1]["type"] == "done"
    calls = [json.loads(r.content) for r in seen if r.url.path == "/api/generate"]
    assert len(calls) == 3 and "half" in calls[-1]["prompt"]
    assert rows(client, url)[1]["text"] == "half rest"


def test_stop_live_job_and_resume(client, tmp_path, monkeypatch):
    from models.schemas import ParagraphRequest
    from services import ollama_service
    import main

    url, doc = setup_book(client, tmp_path)
    service = doc["paragraphs"]
    calls = []

    async def stream_model(text, lang, model, left, right, partial, **opts):
        calls.append(partial)
        if not partial:
            yield "first "
            await asyncio.Event().wait()
        else:
            yield "last"
            opts["usage"].finish({"done_reason": "stop"})

    monkeypatch.setattr(ollama_service, "stream_translate", stream_model)

    async def run():
        p = service.index.page(1)[0]
        req = ParagraphRequest(paragraph_id=p.paragraph_id)
        async for event in service.stream([p], req):
            if event["type"] == "token":
                await main.stop_job(url.split("/")[-1], event["job_id"])
        assert event["type"] == "stopped" and event["entry"]["partial"] == "first "
        req.action = "resume"
        events = [e async for e in service.stream([p], req)]
        assert calls == ["", "first "]
        assert events[-2]["entry"]["text"] == "first last"
        assert not service.jobs

    asyncio.run(asyncio.wait_for(run(), 3))


@pytest.mark.parametrize("stop_both", [False, True])
def test_detach_shared_listener(client, tmp_path, monkeypatch, stop_both):
    from models.schemas import ParagraphRequest
    from services.translation_repository import Version, TranslationKey
    _, doc = setup_book(client, tmp_path)
    service = doc["paragraphs"]
    p = service.index.page(1)[0]

    async def run():
        gate = asyncio.Event()
        started = asyncio.Event()
        calls = []

        async def generate(*args):
            calls.append(1)
            started.set()
            try:
                await gate.wait()
            except asyncio.CancelledError:
                return Version("late response")
            return Version("done")

        monkeypatch.setattr(service, "_generate", generate)
        async def consume():
            return [e["type"] async for e in service.stream([p], ParagraphRequest(page=1))]

        a, b = [asyncio.create_task(consume()) for _ in range(2)]
        await started.wait()
        one, two = service.jobs.values()
        service.stop(one)
        if stop_both:
            service.stop(two)
        try:
            assert await asyncio.wait_for(asyncio.shield(a), 1) == ["job", "start", "stopped"]
            if stop_both:
                assert await asyncio.wait_for(asyncio.shield(b), 1) == ["job", "start", "stopped"]
            else:
                assert not b.done()
        finally:
            gate.set()
            await asyncio.gather(a, b)
        entry = service.repo.read(TranslationKey.for_paragraph(p, "fa"))
        assert calls == [1]
        if stop_both:
            assert entry.state == "stopped" and entry.current is None
        else:
            assert b.result() == ["job", "start", "paragraph_done", "done"]
            assert entry.current.text == "done"
        assert not service.listeners

    asyncio.run(run())


def test_cached_manual_edit_survives_page_resume(client, tmp_path, mock_ollama):
    url, _ = setup_book(client, tmp_path)
    fake(mock_ollama, {"response": "raw", "done": True})
    stream(client, url, page=1)
    row = rows(client, url)[0]
    path = url + "/paragraphs/" + row["paragraph_id"] + "/versions"
    client.post(path, json={"action": "edit", "revision": row["revision"], "text": "edited"})
    fake(mock_ollama, {"response": "bad", "done": True, "done_reason": "length"})
    assert stream(client, url, paragraph_id=row["paragraph_id"], action="restart",
                  expected_revisions=page_revisions(client, url))[-1]["type"] == "error"
    calls = fake(mock_ollama, {"response": "replaced", "done": True})
    stream(client, url, page=1, action="resume")
    assert rows(client, url)[0]["text"] == "edited"
    assert not calls


def test_resume_does_not_duplicate_echoed_prefix():
    from services.paragraph_translation import join_partial
    assert join_partial("ترجمهٔ آزمایشی ", "ترجمهٔ آزمایشی برای مطالعه") == "ترجمهٔ آزمایشی برای مطالعه"
    assert join_partial("a long prefix", "a long prefix") == "a long prefix"
    assert join_partial("Auto", "matic") == "Automatic"
    assert join_partial("first ", " last") == "first last"
    assert join_partial("first ", "last") == "first last"


def test_refine_cancel_preserves_original(client, tmp_path, mock_ollama, monkeypatch):
    from models.schemas import VersionRequest
    from services import ollama_service
    url, doc = setup_book(client, tmp_path)
    fake(mock_ollama, {"response": "original", "done": True})
    stream(client, url, page=1)
    row = rows(client, url)[0]
    service = doc["paragraphs"]

    async def never_return(*args, **kwargs):
        await asyncio.Event().wait()

    async def disconnected():
        return True

    monkeypatch.setattr(ollama_service, "refine_translation", never_return)
    req = VersionRequest(action="refine", revision=row["revision"])
    p = service.index.page(1)[0]
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(asyncio.wait_for(service.change(p, req, disconnected), 2))
    assert rows(client, url)[0]["text"] == "original"


def test_model_choice_and_new_language(client, tmp_path, mock_ollama):
    url, _ = setup_book(client, tmp_path)
    pid = rows(client, url)[0]["paragraph_id"]

    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "alpha"}, {"name": "beta"}]})
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": []})
        return httpx.Response(200, json={"response": "ok", "done": True})

    seen = mock_ollama(handler)
    for model, language, action in [("alpha", "fa", "start"), ("beta", "fa", "start"),
                                    ("beta", "de", "start"), ("beta", "fa", "restart")]:
        events = stream(client, url, paragraph_id=pid, model=model, target_lang=language, action=action,
                        expected_revisions=page_revisions(client, url) if action == "restart" else {})
        assert events[-1]["type"] == "done"
    payloads = [json.loads(r.content) for r in seen if r.url.path == "/api/generate"]
    assert [p["model"] for p in payloads] == ["alpha", "beta", "beta"]
    assert "German" in payloads[1]["prompt"]
    assert rows(client, url)[0]["model"] == "beta"


def marker_book(client, tmp_path):
    from pdf_fixtures import draw_pdf

    def draw(page):
        page.insert_text((40, 100), "The first paragraph is here.", fontsize=12)
        page.insert_text((40, 180), "26", fontsize=12)
        page.insert_text((40, 260), "The last paragraph has a note.", fontsize=12)
        page.insert_text((40 + 0.1 + _width("The last paragraph has a note."), 253), "9", fontsize=8)

    key, doc = upload(client, draw_pdf(tmp_path, draw))
    return f"/api/document/{key}", doc


def _width(text):
    import fitz
    return fitz.get_text_length(text, fontsize=12)


def test_text_without_letters_is_not_translated(client, tmp_path, mock_ollama):
    from services.progress import translation_progress
    url, doc = marker_book(client, tmp_path)
    assert [r["translatable"] for r in rows(client, url)] == [True, False, True]
    seen = fake(mock_ollama, {"response": "ترجمه", "done": True})
    assert stream(client, url, page=1)[-1]["type"] == "done"
    prompts = [json.loads(r.content)["prompt"] for r in seen if r.url.path == "/api/generate"]
    assert len(prompts) == 2 and not any('"target": "26"' in prompt for prompt in prompts)
    assert translation_progress(doc["paragraph_index"], doc["paragraphs"].repo, "fa")[:2] == (2, 2)


def test_kept_marker_is_not_repeated(client, tmp_path, mock_ollama):
    url, _ = marker_book(client, tmp_path)
    row = rows(client, url)[2]
    fake(mock_ollama, {"response": "یادداشت⁹ دارد.", "done": True})
    assert stream(client, url, paragraph_id=row["paragraph_id"])[-2]["entry"]["text"] == "یادداشت⁹ دارد."


@pytest.mark.parametrize("answer", ["یادداشت دارد.", "یادداشت دارد. [9]", "یادداشت دارد.9"])
def test_missing_marker_is_restored(client, tmp_path, mock_ollama, answer):
    url, _ = marker_book(client, tmp_path)
    row = rows(client, url)[2]
    assert row["source"].endswith("note.⁹")
    fake(mock_ollama, {"response": answer, "done": True})
    events = stream(client, url, paragraph_id=row["paragraph_id"])
    assert events[-2]["entry"]["text"] == "یادداشت دارد.⁹"


def test_edited_text_is_untouched(client, tmp_path, mock_ollama):
    url, _ = marker_book(client, tmp_path)
    fake(mock_ollama, {"response": "یادداشت دارد.⁹", "done": True})
    row = rows(client, url)[2]
    stream(client, url, paragraph_id=row["paragraph_id"])
    path = url + "/paragraphs/" + row["paragraph_id"] + "/versions"
    revision = rows(client, url)[2]["revision"]
    refined = {"action": "refine", "revision": revision}
    fake(mock_ollama, {"response": "یک یادداشت دارد.", "done": True})
    entry = client.post(path, json=refined).json()
    assert entry["text"] == "یک یادداشت دارد.⁹"
    entry = client.post(path, json={"action": "edit", "revision": entry["revision"], "text": "متن من"}).json()
    assert entry["text"] == "متن من"
    entry = client.post(path, json={"action": "refine", "revision": entry["revision"]}).json()
    assert entry["text"] == "یک یادداشت دارد."
