"""Run python backend/tests/browser_warmup.py after building frontend/dist.
Requires Chrome (or TEST_CHROME), like browser_memory. Fake Ollama, temporary storage,
test_docs/ only. Set SHOTS to a folder to save screenshots.
"""
import asyncio
import base64
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time

import httpx

from browser_memory import browser_tools, run, main, wait, ROOT

A, B = "qwen3:4b-instruct", "other:1b"
OOM = "model requires more system memory"
real_warm_up = main.ollama_service.warm_up  # run() replaces it with a fake
loads = []  # the model of every load request that reached Ollama
in_memory = []
gate = threading.Event()  # a load answers when this is set
load_fails = []
ps_down = []


async def installed(**kw):
    return [A, B]


async def fake_ollama(self, request):
    if request.url.path == "/api/ps":
        if ps_down:
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(200, json={"models": [{"name": name} for name in in_memory]})
    assert request.url.path == "/api/generate", request.url.path
    body = json.loads(request.content)
    assert "prompt" not in body
    loads.append(body["model"])
    assert await asyncio.to_thread(gate.wait, 30)
    if load_fails:
        return httpx.Response(500, json={"error": OOM})
    in_memory[:] = [body["model"]]
    return httpx.Response(200, json={"done": True, "done_reason": "load"})


def scenario(ws, url, path):
    send, js, check = browser_tools(ws)
    main.ollama_service.list_models = installed
    main.ollama_service.warm_up = real_warm_up
    httpx.AsyncHTTPTransport.handle_async_request = fake_ollama
    chip = "document.querySelector('header [aria-haspopup=listbox]')"
    options = "Array.from(document.querySelectorAll('[role=option]')).map(o => o.innerText.replace(/\\s+/g, ' ').trim())"

    def shot(name):
        if folder := os.environ.get("SHOTS"):
            data = send("Page.captureScreenshot")["data"]
            Path(folder, name + ".png").write_bytes(base64.b64decode(data))

    def status(text):
        check(f"{chip}?.innerText.includes('{text}')")

    def opened():
        check("!!document.querySelector('[data-pid]')")

    def upload(source=ROOT / "test_docs/sample-2pages.pdf"):
        node = send("DOM.getDocument")["root"]["nodeId"]
        target = send("DOM.querySelector", nodeId=node, selector="input[type=file]")["nodeId"]
        send("DOM.setFileInputFiles", nodeId=target, files=[str(source)])
        opened()

    def menu(is_open):
        if js("!!document.querySelector('[role=listbox]')") != is_open:
            js(f"{chip}.click()")
        check(f"!!document.querySelector('[role=listbox]') === {str(is_open).lower()}")

    def pick(name):
        menu(True)
        js(f"Array.from(document.querySelectorAll('[role=option]')).find(o => o.innerText.includes('{name}')).click()")
        check(f"{chip}.innerText.includes('{name}')")

    def press(label):
        find = f"Array.from(document.querySelectorAll('button:enabled')).find(b => b.innerText.trim() === '{label}')"
        check(f"!!({find})")
        js(f"({find}).click()")

    def library():
        js("document.querySelector('#return-library').click()")
        check("!!document.querySelector('.library-card')")

    alert = "(document.querySelector('[role=alert]')?.innerText || '')"

    # 1. Nothing loads in the library; opening a book loads the model once
    send("Page.navigate", url=url)
    check("!!document.querySelector('input[type=file]')")
    time.sleep(1)
    assert loads == []
    upload()
    status("در حال بارگذاری در حافظه…")
    wait(lambda: loads == [A])
    print("dot", js(f"getComputedStyle({chip}.querySelector('span')).backgroundColor"),
          "text", js(f"getComputedStyle({chip}).fontSize"), "height", js(f"{chip}.offsetHeight"), flush=True)
    shot("warming")
    send("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=1, mobile=True)
    check("document.documentElement.scrollWidth <= 390")
    shot("warming-narrow")
    send("Emulation.clearDeviceMetricsOverride")
    gate.set()
    status("آماده")
    time.sleep(.6)
    assert loads == [A] and not js(alert)
    print("opening a book loads the model once OK", flush=True)

    # 2. The menu asks Ollama again every time it opens
    menu(True)
    check(f"{options}[0] === '{A} پیش‌فرض · در حافظه' && {options}[1] === '{B} نصب‌شده'")
    shot("menu")
    menu(False)
    in_memory.clear()
    menu(True)
    time.sleep(.4)
    assert js(options) == [A + " پیش‌فرض", B + " نصب‌شده"]
    menu(False)
    ps_down.append(1)
    menu(True)
    check(f"{alert}.includes('ollama serve')")
    assert len(js(options)) == 2
    ps_down.clear()
    menu(False)
    js("document.querySelector('[role=alert] button').click()")
    print("menu shows what is in memory OK", flush=True)

    # 3. Another model picked during a translation loads only after it ends
    generate = main.ollama_service.stream_translate
    entered, release = threading.Event(), threading.Event()

    async def slow(*args, **kwargs):
        entered.set()
        assert await asyncio.to_thread(release.wait, 30)
        async for token in generate(*args, **kwargs):
            yield token

    main.ollama_service.stream_translate = slow
    press("ترجمهٔ صفحه")
    assert entered.wait(5)
    gate.clear()
    pick(B)
    time.sleep(1.2)
    assert loads == [A], loads
    release.set()
    wait(lambda: loads == [A, B])
    status("در حال بارگذاری در حافظه…")
    menu(True)  # an open menu follows the load
    gate.set()
    status("آماده")
    check(f"{options}[1] === '{B} نصب‌شده · در حافظه'")
    menu(False)
    print("a model picked during a translation waits for its end OK", flush=True)

    # 4. Starting a translation does not drop the load that is running
    gate.clear()
    entered.clear()
    release.clear()
    pick(A)
    wait(lambda: loads == [A, B, A])
    js("document.querySelector('button[aria-label*=بعد]').click()")
    check("document.getElementById('page-number').value === '۲'")
    press("ترجمهٔ صفحه")
    assert entered.wait(5)
    time.sleep(.5)
    status("در حال بارگذاری در حافظه…")
    gate.set()
    status("آماده")
    release.set()
    check("document.body.innerText.includes('ترجمه کامل شد')")
    time.sleep(.6)
    assert loads == [A, B, A]
    main.ollama_service.stream_translate = generate
    print("translating while the model loads OK", flush=True)

    # 5. Leaving while the model loads: a late failure says nothing in the library
    gate.clear()
    pick(B)
    wait(lambda: loads == [A, B, A, B])
    load_fails.append(1)
    library()
    gate.set()
    time.sleep(.8)
    assert not js(alert)
    print("leaving while the model loads OK", flush=True)

    # 6. A failed load is reported, and the book still works
    js("document.querySelector('.library-open').click()")
    opened()
    check(f"{alert}.includes('{OOM}')")
    shot("failed")
    status("آماده")
    assert len(loads) == 5
    js("document.querySelector('[data-pid]').click()")  # The tools belong to the selected paragraph.
    press("از اول")
    press("ترجمهٔ دوباره")
    check("document.body.innerText.includes('Synthetic translation.')")
    load_fails.clear()
    print("failed load is shown and does not block OK", flush=True)

    # 7. Going back to a model used earlier also waits for the work of another one
    library()
    upload(path)
    wait(lambda: len(loads) == 6)
    status("آماده")
    time.sleep(.5)
    page, ahead, used = threading.Event(), threading.Event(), []

    async def staged(*args, background, **kwargs):
        used.append((args[2], background))
        assert await asyncio.to_thread((ahead if background else page).wait, 30)
        async for token in generate(*args, **kwargs):
            yield token

    main.ollama_service.stream_translate = staged
    js("document.querySelector('[role=switch]').click()")
    press("ترجمهٔ صفحه")
    wait(lambda: used == [(B, False)])
    pick(A)
    page.set()
    wait(lambda: (A, True) in used)  # the next page is translated ahead with A
    before = len(loads)
    pick(B)
    time.sleep(1.2)
    assert len(loads) == before, loads
    ahead.set()
    wait(lambda: len(loads) == before + 1)
    time.sleep(.6)
    assert loads[before:] == [B]
    main.ollama_service.stream_translate = generate
    print("going back to an earlier model waits for running work OK", flush=True)

    # 8. A model that is not installed: the chip says so, no request is sent
    js("localStorage.setItem('model', 'gone:1b')")
    send("Page.navigate", url=url + "/?again")
    check("!!document.querySelector('.library-open')")
    before = len(loads)
    js("document.querySelector('.library-open').click()")
    opened()
    status("نصب نیست")
    time.sleep(.8)
    assert len(loads) == before and not js(alert)
    print("missing model sends no request OK", flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        run(Path(temp), scenario)
