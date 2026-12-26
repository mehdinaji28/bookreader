"""Optional local smoke test. Serve the built app on a fresh port with synthetic storage."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from websockets.exceptions import ConnectionClosed
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import urlopen

import httpx
import uvicorn
from fastapi.staticfiles import StaticFiles
from fastapi.responses import JSONResponse
from websockets.sync.client import connect

from pdf_fixtures import make_pdf

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
os.environ["TRANSLATE_TESTING"] = "1"
import main
from db.translations import SQLiteRepository
from services.translation_repository import TranslationKey, Version

calls = []
delete_errors = [404, 409]


async def models(**kw):
    return ["qwen3:4b-instruct"]


async def warm_up(model, disconnected=None):
    return model


async def chat(selected, question, *args):
    assert "Synthetic translation" in selected
    return "Mock reply."


async def offline(*args, **kwargs):
    raise AssertionError("Unexpected outgoing model request")


async def generate(*args, usage, **kw):
    calls.append(1)
    usage.model = "qwen3:4b-instruct"
    yield "Synthetic translation."
    usage.finish({"done_reason": "stop"})


class FailTwice:
    """Not `@app.middleware("http")`: that one hides a dropped request from the app."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        app = self.app
        if scope["type"] == "http" and scope["method"] == "DELETE" and delete_errors:
            code = delete_errors.pop(0)
            app = JSONResponse({"detail": f"test-{code}"}, status_code=code)
        await app(scope, receive, send)


main.app.add_middleware(FailTwice)


def wait(read, seconds=8):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        result = read()
        if result:
            return result
        time.sleep(.08)
    raise AssertionError("Browser timeout")


def browser_tools(ws):
    def send(method, **params):
        ws.send(json.dumps(dict(id=1, method=method, params=params)))
        while True:
            res = json.loads(ws.recv(timeout=6))
            if res.get("id") == 1:
                return res["result"]

    def js(expression):
        response = send("Runtime.evaluate", expression=expression, returnByValue=True)
        if "exceptionDetails" in response:
            raise AssertionError(response["exceptionDetails"])
        return response["result"].get("value")

    def check(expression):
        try:
            return wait(lambda: js(expression))
        except AssertionError:
            print(ascii(js("document.body.innerText.slice(0,450)")))
            raise AssertionError(expression)

    return send, js, check


def exercise(ws, url, path):
    send, js, check = browser_tools(ws)

    def upload():
        send("Page.navigate", url=url)
        time.sleep(.35)
        check("!!document.querySelector('input[type=file]')")
        node = send("DOM.getDocument")["root"]["nodeId"]
        target = send("DOM.querySelector", nodeId=node, selector="input[type=file]")["nodeId"]
        send("DOM.setFileInputFiles", nodeId=target, files=[str(path)])
        check("document.querySelectorAll('[data-pid]').length === 2")

    def remove(confirm):
        js("document.querySelector('button[title*=حذف]').click()")
        check("!!document.querySelector('[role=menuitem]')")
        js("Array.from(document.querySelectorAll('[role=menuitem]')).at(-1).click()")
        check("document.querySelector('[role=alertdialog]')?.innerText.includes('پیشرفت')")
        js(f"document.querySelectorAll('[role=alertdialog] button')[{0 if confirm else 1}].click()")

    upload()
    for number in ("۲", "۳"):
        js("document.querySelector('button[aria-label*=بعد]').click()")
        check(f"document.getElementById('page-number').value === '{number}' && document.querySelectorAll('[data-pid]').length === 2")
        time.sleep(.3)
    pid = js("document.querySelectorAll('[data-pid]')[1].dataset.pid")
    js("document.querySelectorAll('[data-pid]')[1].click()")
    check("document.body.innerText.includes('Synthetic translation.')")
    time.sleep(.5)
    doc = next(iter(main.documents.values()))
    for paragraph in doc["paragraph_index"].page(3):
        doc["translations"].save(TranslationKey.for_paragraph(paragraph, "de"),
                                 Version("Gespeichert."), expected=0)
    js("document.querySelector('[role=switch]').click()")
    for language in ("de", "fa"):
        js(f"""(() => {{
          const select = document.getElementById('target-lang');
          select.value = '{language}';
          select.dispatchEvent(new Event('change', {{bubbles:true}}));
        }})()""")
        check(f"document.getElementById('target-lang').value === '{language}'")
        expected = "Gespeichert." if language == "de" else "Synthetic translation."
        check(f"document.body.innerText.includes('{expected}')")
        check("document.querySelectorAll('[data-pid]').length === 2")
        time.sleep(.5)
        assert js("document.querySelector('.pair.active')?.dataset.pid") == pid, language
        doc = next(iter(main.documents.values()))
        position = doc["storage"].position(doc["document_fingerprint"])
        assert (position["last_page"], position["last_paragraph"]) == (3, pid)
        assert len(calls) == 1
    print("language change preserves selection without generation OK", flush=True)
    path = path.rename(path.with_name("renamed.pdf"))
    for _ in range(2):
        upload()
        check(f"document.querySelector('.pair.active')?.dataset.pid === '{pid}'")
        for i in range(3):
            js(f"document.querySelectorAll('[role=group][aria-label*=خواندن] button')[{i}].click()")
            check(f"document.querySelector('.pair.active')?.dataset.pid === '{pid}'")
            time.sleep(.15)
    assert len(calls) == 1
    print("position, three views and saved translation OK", flush=True)
    wait(lambda: len(main.documents) == 1)
    js("""(() => {
      const paragraph = document.querySelector('.pair.active p');
      window.getSelection().selectAllChildren(paragraph);
      paragraph.dispatchEvent(new MouseEvent('mouseup', {bubbles:true}));
    })()""")
    check("document.querySelector('.reading-excerpt')?.innerText.includes('Mock reply.')")
    js("Array.from(document.querySelectorAll('button')).find(b => b.innerText === 'ادامه در گفتگو').click()")
    check("!!document.querySelector('#chat-question')")
    js("document.querySelector('#chat-question').focus()")
    send("Input.insertText", text="Explain")
    check("!!document.querySelector('button[aria-label=فرستادن]:enabled')")
    js("document.querySelector('button[aria-label=فرستادن]').click()")
    check("document.querySelector('aside[aria-label*=گفتگو]')?.innerText.includes('Mock reply.')")
    print("session release, quick look and chat OK", flush=True)
    # Change the saved entry in a second session while confirmation is open.
    restart = "document.querySelector('.pair.active [aria-label=\"ترجمه از اول\"]').click()"
    confirm = "document.querySelector('[role=alertdialog] button').click()"
    js(restart)
    check("!!document.querySelector('[role=alertdialog]')")
    doc = next(iter(main.documents.values()))
    other = SQLiteRepository(doc["storage"])
    key = TranslationKey.for_paragraph(doc["paragraph_index"].get(pid), "fa")
    try:
        other.save(key, Version("New manual edit.", "edited"), expected=other.read(key).revision)
    finally:
        other.close()
    js(confirm)
    check("document.body.innerText.includes('New manual edit.')")
    check("document.body.innerText.includes('ترجمه تغییر کرده')")
    assert len(calls) == 1
    js(restart)
    check("!!document.querySelector('[role=alertdialog]')")
    js(confirm)
    check("document.querySelector('.pair.active p')?.innerText.includes('Synthetic translation.')")
    assert len(calls) == 2
    print("stale confirmation blocked, fresh restart OK", flush=True)
    remove(False)
    remove(True)
    check("document.body.innerText.includes('test-404')")
    assert js("!!document.querySelector('[data-pid]')")
    remove(True)
    check("document.querySelector('[role=alertdialog]')?.innerText.includes('test-409')")
    assert js("!!document.querySelector('[data-pid]')")
    js("document.querySelector('[role=alertdialog] button').click()")
    check("!document.querySelector('[data-pid]')")
    assert not list(main.UPLOAD_DIR.iterdir())
    upload()
    assert not js("document.body.innerText.includes('Synthetic translation.')")
    assert len(calls) == 2
    print("cancel, 404, 409, delete and fresh upload OK")

    # The browser still sees a pending paragraph when another reader's
    # replacement fails. An ordinary click must refresh, not overwrite it.
    doc = next(iter(main.documents.values()))
    first = doc["paragraph_index"].page(1)[0]
    key = TranslationKey.for_paragraph(first, "fa")
    other = SQLiteRepository(doc["storage"])
    try:
        other.save(key, Version("Keep this edit.", "edited"), expected=0)
        other.transition(key, "queued", expected=1)
        other.transition(key, "translating", expected=2)
        other.transition(key, "failed", expected=3)
    finally:
        other.close()
    js("document.querySelector('[data-pid]').click()")
    check("document.body.innerText.includes('Keep this edit.')")
    check("document.body.innerText.includes('ترجمه تغییر کرده')")
    assert len(calls) == 2
    js("Array.from(document.querySelectorAll('.pair.active button')).find(b => b.innerText === 'تلاش دوباره').click()")
    check("document.querySelector('.pair.active p')?.innerText.includes('Synthetic translation.')")
    assert len(calls) == 3
    print("stale resume blocked, explicit retry OK", flush=True)

    # A separate reader starts work before the browser opens the same PDF.
    path = make_pdf(path.parent, [[(30, 90, "Shared one."), (30, 310, "Shared two.")]], "shared.pdf")
    with httpx.Client(base_url=url, trust_env=False, timeout=30) as client, ThreadPoolExecutor(1) as pool:
        owner = client.post("/api/upload", files={"file": ("copy.pdf", path.read_bytes())}).json()["document_id"]
        service = main.documents[owner]["paragraphs"]
        for finish_first, paragraph in zip((False, True), service.index.page(1), strict=True):
            before = len(calls)
            key = TranslationKey.for_paragraph(paragraph, "fa")
            entered, release = threading.Event(), threading.Event()

            async def delayed(*args, **kwargs):
                entered.set()
                assert await asyncio.to_thread(release.wait, 20)
                async for token in generate(*args, **kwargs):
                    yield token

            main.ollama_service.stream_translate = delayed
            try:
                future = pool.submit(client.post, f"/api/document/{owner}/translate/stream",
                                     json={"paragraph_id": paragraph.paragraph_id})
                assert entered.wait(5)
                upload()
                row = f"document.querySelector('[data-pid=\"{paragraph.paragraph_id}\"]')"
                check(f"!!{row}?.querySelector('.ghost')")  # shown as not translated yet
                assert service.repo.read(key).state == "translating"
                if finish_first:
                    release.set()
                    future.result(timeout=5).raise_for_status()
                js(f"{row}.click()")
                if not finish_first:
                    wait(lambda: len(service.listeners.get(key, ())) == 2)
                    release.set()
                    future.result(timeout=5).raise_for_status()
                check(f"{row}?.querySelector('p')?.innerText.includes('Synthetic translation.')")
                assert len(calls) == before + 1
            finally:
                release.set()
                main.ollama_service.stream_translate = generate
    print("join active translation and read already finished result OK")


def run(folder, scenario=exercise, profile_name="browser"):
    main.UPLOAD_DIR = folder / "uploads"
    main.DB_PATH = folder / "test.sqlite3"
    os.environ["TRANSLATE_TEST_ROOT"] = str(folder)
    os.environ["DEFAULT_MODEL"] = "qwen3:4b-instruct"
    main.ollama_service.list_models = models
    main.ollama_service.chat_with_context = chat
    main.ollama_service.warm_up = warm_up
    httpx.AsyncHTTPTransport.handle_async_request = offline
    main.ollama_service.stream_translate = generate
    if not any(isinstance(getattr(route, "app", None), StaticFiles) for route in main.app.routes):
        main.app.mount("/", StaticFiles(directory=ROOT / "frontend/dist", html=True))
    path = make_pdf(folder, [[(30, 90, f"First {i}."), (30, 310, f"Second {i}.")] for i in range(4)])
    profile = folder / profile_name
    browser = os.environ.get("TEST_CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(main.app, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        wait(lambda: server.started)
        chrome = subprocess.Popen([browser, "--headless=new", "--remote-debugging-port=0",
                                   f"--user-data-dir={profile}", "--disable-background-networking",
                                   "--no-first-run", "--no-default-browser-check", "--disable-sync",
                                   "--window-size=1440,960", "about:blank"], stderr=subprocess.DEVNULL)
        try:
            port = profile / "DevToolsActivePort"
            wait(port.exists)
            address = "http://127.0.0.1:" + port.read_text().splitlines()[0]
            pages = json.load(urlopen(address + "/json/list", timeout=5))
            page = next(p for p in pages if p["type"] == "page")
            with connect(page["webSocketDebuggerUrl"], proxy=None) as ws:
                try:
                    scenario(ws, url, path)
                finally:
                    with suppress(ConnectionClosed):
                        ws.send(json.dumps({"id": 2, "method": "Browser.close"}))
        finally:
            server.should_exit = True
            thread.join(5)
            try:
                chrome.wait(timeout=4)
            except subprocess.TimeoutExpired:
                chrome.terminate()
                chrome.wait(timeout=4)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        run(Path(temp))
