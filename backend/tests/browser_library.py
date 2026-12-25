"""Run python backend/tests/browser_library.py after building frontend/dist.
Requires Chrome (or TEST_CHROME) and the same dependencies as browser_memory.
Add "persistence" or "fixes" to run one part; the parts can run side by side.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import threading
import time

from fastapi.responses import JSONResponse
import httpx

from browser_memory import browser_tools, run, main, calls, delete_errors, wait, ROOT

saved = {}
requests = []
fail_list = [True]
deletes = []
save_errors = []  # one item per save: True fails it
position_errors = {}  # "code": every position request fails with it
held = {}  # "gate": the next position request waits for it before reaching the database


@main.app.middleware("http")
async def simulate(request, call_next):
    requests.append(request.url.path)
    if request.url.path == "/api/library" and request.query_params.get("language") == "de":
        await asyncio.sleep(.4)
    if request.url.path == "/api/library" and fail_list:
        await asyncio.sleep(.8)
        fail_list.clear()
        return JSONResponse({"detail": "test-offline"}, status_code=503)
    if request.method == "DELETE":
        deletes.append(request.url.path)
        await asyncio.sleep(.3)
    if request.url.path.endswith("/versions") and save_errors and save_errors.pop(0):
        return JSONResponse({"detail": "test-save"}, status_code=409)
    if request.url.path.endswith("/position") and position_errors:
        return JSONResponse({"detail": "test-position"}, status_code=position_errors["code"])
    if request.url.path.endswith("/position") and "gate" in held:
        gate = held.pop("gate")
        held["entered"].set()
        await asyncio.to_thread(gate.wait, 20)
    return await call_next(request)


def scenario(ws, url, path):
    send, js, check = browser_tools(ws)

    def click(selector):
        check(f'!!document.querySelector("{selector}:enabled")')
        js(f'document.querySelector("{selector}").click()')

    def upload(source):
        node = send("DOM.getDocument")["root"]["nodeId"]
        target = send("DOM.querySelector", nodeId=node, selector="input[type=file]")["nodeId"]
        send("DOM.setFileInputFiles", nodeId=target, files=[str(source)])
        check("!!document.querySelector('[data-pid]')")

    def count(n):
        check(f"document.querySelectorAll('.library-card').length === {n}")

    send("Page.navigate", url=url)
    check("!!document.querySelector('.library')")
    phase = saved.get("phase", 0)
    if phase == 0:
        check("document.body.innerText.includes('در حال دریافت')")
        check("document.body.innerText.includes('test-offline')")
        click(".library-retry")
        check("document.body.innerText.includes('هنوز کتابی ندارید')")
        upload(ROOT / "test_docs/sample.docx")
        click("#return-library")
        count(1)
        upload(ROOT / "test_docs/sample.pdf")
        click("#return-library")
        count(2)
        upload(ROOT / "test_docs/sample-2pages.pdf")
        click("#return-library")
        count(3)
        check("document.querySelector('.featured .library-progress').innerText.includes('نامشخص')")
        check("document.querySelector('.library-stack .library-progress').innerText.includes('۰٪')")
        check("getComputedStyle(document.querySelector('.featured')).backgroundImage.includes('linear-gradient')")
        check("getComputedStyle(document.querySelector('.library-cover')).width === '109px'")
        check("getComputedStyle(document.querySelector('.library h1')).fontSize === '28px'")
        for remaining in (2, 1):
            click(".library-delete")
            click("[role=alertdialog] button")
            check("!document.querySelector('[role=alertdialog]')")
            count(remaining)
        upload(path)
        click("button[aria-label*=بعد]")
        check("document.getElementById('page-number').value === '۲' && document.querySelectorAll('[data-pid]').length === 2")
        saved["pid"] = js("document.querySelectorAll('[data-pid]')[1].dataset.pid")
        js("document.querySelectorAll('[data-pid]')[1].click()")
        check("document.body.innerText.includes('Synthetic translation.')")
        click("#return-library")
        count(2)
        upload(path)
        click("#return-library")
        count(2)
        assert len(calls) == 1
        print("loading, retry, add, position and duplicate OK")
    elif phase == 1:
        count(2)
        assert js("document.querySelector('.library-card').innerText.includes('book.pdf')")
        before = js("document.querySelector('.library-cover').style.backgroundColor")
        for lang in ["de", "fa"]:
            js(f"""(() => {{const s=document.querySelector('#target-lang');s.value='{lang}';
                s.dispatchEvent(new Event('change',{{bubbles:true}}))}})()""")
        count(2)
        check("document.querySelector('.library-progress').innerText.includes('فارسی')")
        assert js("document.querySelector('.library-cover').style.backgroundColor") == before
        click(".library-open")
        check("document.body.innerText.includes('Synthetic translation.')")
        assert js("document.querySelector('.pair.active')?.dataset.pid") == saved["pid"]
        assert js("document.getElementById('page-number').value") == "۲"
        assert "/api/upload" not in requests and len(calls) == 1
        click("#return-library")
        count(2)
        send("Emulation.setDeviceMetricsOverride", width=360, height=800, deviceScaleFactor=1, mobile=True)
        for theme in ["تیره", "روشن"]:
            check("document.querySelector('.library').scrollWidth <= 360 && document.documentElement.scrollWidth <= 360")
            click(f"button[title*={theme}]")
        js("document.querySelector('.library-delete').focus()")
        click(".library-delete")
        check("!!document.querySelector('[role=alertdialog]')")
        send("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape")
        check("document.activeElement.matches('.library-delete')")
        delete_errors.append(409)
        click(".library-delete")
        click("[role=alertdialog] button")
        check("document.querySelector('[role=alertdialog]')?.innerText.includes('test-409')")
        click("[role=alertdialog] button")
        count(1)
        print("restart, translation, narrow themes, cancel, retry and delete OK")
    else:
        count(1)
        assert js("document.querySelector('.library-card').innerText.includes('sample.docx')")
        click(".library-open")
        check("document.body.innerText.includes('انتخاب دوباره')")
        click(".library-recover")
        node = send("DOM.getDocument")["root"]["nodeId"]
        target = send("DOM.querySelector", nodeId=node, selector="input[type=file]")["nodeId"]
        send("DOM.setFileInputFiles", nodeId=target, files=[str(ROOT / "test_docs/sample.pdf")])
        check("document.body.innerText.includes('مطابقت ندارد')")
        count(1)
        click(".library-recover")
        upload(ROOT / "test_docs/sample.docx")
        click("#return-library")
        count(1)
        click(".library-delete")
        click("[role=alertdialog] button")
        check("document.body.innerText.includes('هنوز کتابی ندارید')")
        print("persistent deletion, missing file recovery and empty state OK")
    saved["phase"] = phase + 1


def fixes(ws, url, path):
    """Unsaved edits, position order, the side navigation and a failed deletion."""
    send, js, check = browser_tools(ws)
    dialog = "document.querySelector('[role=alertdialog]')"

    def click(selector):
        check(f'!!document.querySelector("{selector}:enabled")')
        js(f'document.querySelector("{selector}").click()')

    def press(label, root="document"):
        found = f"Array.from({root}?.querySelectorAll('button:enabled') || []).find(b => b.innerText.trim() === '{label}')"
        check(f"!!({found})")
        js(f"({found}).click()")

    def key(name, **more):
        for kind in ("keyDown", "keyUp"):
            send("Input.dispatchKeyEvent", type=kind, key=name, code=name, **more)

    def choose(source):
        node = send("DOM.getDocument")["root"]["nodeId"]
        target = send("DOM.querySelector", nodeId=node, selector="input[type=file]")["nodeId"]
        send("DOM.setFileInputFiles", nodeId=target, files=[str(source)])

    def upload(source):
        choose(source)
        check("!!document.querySelector('[data-pid]')")

    def on_page(number):
        check(f"document.getElementById('page-number')?.value === '{number}'"
              " && document.querySelectorAll('[data-pid]').length === 2")

    def language(code):
        js(f"""(() => {{const s=document.querySelector('#target-lang');s.value='{code}';
            s.dispatchEvent(new Event('change',{{bubbles:true}}))}})()""")

    def type_in(i, text):
        js(f"""(() => {{const t=document.querySelectorAll('textarea.reading-fa')[{i}];
            Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(t,'{text}');
            t.dispatchEvent(new Event('input',{{bubbles:true}}))}})()""")

    def typed(i, text):
        check(f"document.querySelectorAll('textarea.reading-fa')[{i}]?.value === '{text}'")

    def edit_page():
        check("document.querySelector('.dock')?.innerText.includes('ترجمه کامل شد')")
        click("button[aria-label='کارهای صفحه']")
        press("ویرایش صفحه")

    def in_library(n):
        check(f"!document.querySelector('[data-pid]') && document.querySelectorAll('.library-card').length === {n}")
        wait(lambda: not main.documents)

    def shows(text):
        check(f"document.querySelector('.book-rows')?.innerText.includes('{text}')")

    send("Page.navigate", url=url)
    check("!!document.querySelector('.library')")
    check("document.body.innerText.includes('هنوز کتابی ندارید')")

    # 11. Unsaved edits
    upload(path)
    for i in range(2):
        js(f"document.querySelectorAll('[data-pid]')[{i}].click()")
        check(f"document.querySelectorAll('[data-pid]')[{i}].innerText.includes('Synthetic translation.')")
        check("!Array.from(document.querySelectorAll('button')).some(b => b.innerText === 'توقف')")
    edit_page()
    click("#return-library")  # an untouched editor is not an unsaved edit
    in_library(1)
    click(".library-open")
    edit_page()
    type_in(0, "First edit.")
    type_in(1, "Second edit.")
    js("document.querySelector('#return-library').focus()")
    click("#return-library")
    press("انصراف", dialog)
    check(f"!{dialog}")
    assert js("document.activeElement.id") == "return-library"
    typed(0, "First edit.")
    save_errors[:] = [True]
    click("#return-library")
    press("ذخیره و بازگشت", dialog)
    check(f"{dialog}?.innerText.includes('test-save')")
    key("Escape")
    check(f"!{dialog}")
    typed(0, "First edit.")
    typed(1, "Second edit.")
    save_errors[:] = [False, True]  # the first paragraph is saved, the second is not
    click("#return-library")
    press("ذخیره و بازگشت", dialog)
    check(f"{dialog}?.innerText.includes('test-save')")
    press("انصراف", dialog)
    typed(0, "Second edit.")
    shows("First edit.")
    # The edit stays unsaved behind another page and another language.
    click("button[aria-label*=بعد]")
    on_page("۲")
    language("de")
    on_page("۲")
    click("#return-library")
    press("ذخیره و بازگشت", dialog)
    in_library(1)
    language("fa")
    click(".library-open")
    on_page("۲")
    click("button[aria-label*=قبل]")
    shows("First edit.")
    shows("Second edit.")
    edit_page()
    type_in(0, "Dropped edit.")
    click("nav button[title=کتابخانه]")
    press("بازگشت بدون ذخیره", dialog)
    in_library(1)
    click(".library-open")
    shows("First edit.")
    assert not js("document.body.innerText.includes('Dropped edit.')")
    print("unsaved edits: cancel, failure, save and discard OK", flush=True)

    # 12. A slow position request cannot overwrite a newer one from another language.
    on_page("۱")
    time.sleep(.4)
    gate = threading.Event()
    held.update(entered=threading.Event(), gate=gate)
    try:
        js("document.querySelectorAll('[data-pid]')[1].click()")
        assert held["entered"].wait(5)
        language("de")
        on_page("۱")
        click("button[aria-label*=بعد]")
        on_page("۲")
        pids = js("Array.from(document.querySelectorAll('[data-pid]')).map(p => p.dataset.pid)")
        js("document.querySelectorAll('[data-pid]')[1].click()")
        check("document.querySelectorAll('[data-pid]')[1].innerText.includes('Synthetic translation.')")
        time.sleep(.5)
    finally:
        gate.set()
    time.sleep(.3)
    click("#return-library")
    in_library(1)
    check("document.querySelector('.library-card').innerText.includes('صفحهٔ ۲ از')")
    click(".library-open")
    on_page("۲")
    check(f"document.querySelector('.pair.active')?.dataset.pid === '{pids[1]}'")
    # Leaving before the new language has loaded still records the last selection.
    time.sleep(.4)
    js("""void (async () => {
        const rendered = () => new Promise(done => setTimeout(done));
        document.querySelectorAll('[data-pid]')[0].click();
        await rendered();
        const s=document.querySelector('#target-lang');s.value='fa';
        s.dispatchEvent(new Event('change',{bubbles:true}));
        await rendered();
        document.querySelector('#return-library').click()})()""")
    in_library(1)
    click(".library-open")
    on_page("۲")
    check(f"document.querySelector('.pair.active')?.dataset.pid === '{pids[0]}'")
    print("position order across languages OK", flush=True)

    # 13. Side navigation
    click("nav button[title=کتابخانه]")
    in_library(1)
    check("document.querySelector('.library-open').innerText.includes('ادامه از صفحهٔ ۲')")
    click(".library-open")
    on_page("۲")
    js("document.querySelector('header button[title*=حالت]').focus()")
    key("Tab", windowsVirtualKeyCode=9)
    assert js("document.activeElement.title") == "کتابخانه"
    key("Enter", windowsVirtualKeyCode=13, text="\r")
    in_library(1)
    click(".library-open")
    on_page("۲")
    click("#return-library")
    in_library(1)
    print("side navigation by click and keyboard OK", flush=True)

    # 14. A failed deletion stays in its own dialog
    upload(ROOT / "test_docs/sample.docx")
    click("#return-library")
    in_library(2)
    target = ".library-stack .library-delete"
    deletes.clear()
    delete_errors[:] = [409]
    js(f"document.querySelector('{target}').focus()")
    click(target)
    press("حذف کن", dialog)
    check(f"{dialog}?.innerText.includes('test-409')")
    key("Escape")
    check(f"!{dialog}")
    assert js(f"document.activeElement.matches('{target}')")
    time.sleep(.4)
    assert len(deletes) == 1
    delete_errors[:] = [409]
    click(target)
    assert not js(f"{dialog}.innerText.includes('test-409')")
    press("حذف کن", dialog)
    assert js(f"{dialog}.querySelectorAll('button:enabled').length") == 0
    key("Escape")
    js(f"{dialog}.querySelector('button').click()")
    check(f"{dialog}?.innerText.includes('test-409')")
    assert js(f"{dialog}.innerText.includes('book.pdf')")
    press("تلاش دوباره", dialog)
    check(f"!{dialog}")
    in_library(1)
    check("document.querySelector('.library-card').innerText.includes('sample.docx')")
    assert len(deletes) == 3 and len(set(deletes)) == 1
    print("failed deletion: message, cancel and retry in the dialog OK", flush=True)

    # 15. Unsaved edits when another document replaces the book, or the tab closes
    docx = ROOT / "test_docs/sample.docx"
    warns = """(() => {const e = new Event('beforeunload', {cancelable: true});
        window.dispatchEvent(e); return e.defaultPrevented})()"""

    def title(name):
        check(f"document.querySelector('header [aria-haspopup=menu]')?.innerText.includes('{name}')"
              " && !!document.querySelector('[data-pid]')")

    def open_book():
        js("""Array.from(document.querySelectorAll('.library-card')).find(c => c.innerText.includes('book.pdf'))
            .querySelector('.library-open').click()""")
        title("book.pdf")

    upload(path)
    press("ترجمهٔ صفحه")
    edit_page()
    assert not js(warns)
    type_in(0, "Kept edit.")
    assert js(warns)
    uploads = requests.count("/api/upload")
    choose(ROOT / "backend/tests/browser_library.py")  # a wrong file is refused before any question
    check("!!document.querySelector('[role=alert]')")
    assert not js(f"!!{dialog}")
    choose(docx)
    press("انصراف", dialog)
    typed(0, "Kept edit.")
    save_errors[:] = [True]
    choose(docx)
    press("ذخیره و باز کردن", dialog)
    check(f"{dialog}?.innerText.includes('test-save')")
    press("انصراف", dialog)
    typed(0, "Kept edit.")
    assert requests.count("/api/upload") == uploads
    choose(docx)
    press("ذخیره و باز کردن", dialog)
    title("sample.docx")
    assert not js(warns)
    assert requests.count("/api/upload") == uploads + 1
    click("#return-library")
    in_library(2)
    open_book()
    shows("Kept edit.")
    edit_page()
    type_in(0, "Dropped edit.")
    choose(docx)
    press("باز کردن بدون ذخیره", dialog)
    title("sample.docx")
    click("#return-library")
    in_library(2)
    open_book()
    shows("Kept edit.")
    assert not js("document.body.innerText.includes('Dropped edit.')")
    print("unsaved edits before a new document or closing the tab OK", flush=True)

    # 16. A failing position request never traps the reader
    time.sleep(.4)
    position_errors["code"] = 503
    js("document.querySelectorAll('[data-pid]')[1].click()")
    click("#return-library")
    in_library(2)
    check("document.body.innerText.includes('موقعیت مطالعه ثبت نشد')")
    position_errors.clear()
    open_book()
    time.sleep(.4)
    position_errors["code"] = 404
    js("document.querySelectorAll('[data-pid]')[0].click()")
    choose(docx)
    title("sample.docx")
    check("document.body.innerText.includes('موقعیت مطالعه ثبت نشد')")
    position_errors.clear()
    click("#return-library")
    in_library(2)
    assert not js("document.body.innerText.includes('موقعیت مطالعه ثبت نشد')")
    print("leaving and replacing a book when its position fails OK", flush=True)

    # 17. Leaving does not wait for a translation that another reader shares
    generate = main.ollama_service.stream_translate
    entered, release = threading.Event(), threading.Event()

    async def delayed(*args, **kwargs):
        entered.set()
        assert await asyncio.to_thread(release.wait, 20)
        async for token in generate(*args, **kwargs):
            yield token

    open_book()
    click("button[aria-label*=بعد]")
    on_page("۲")
    first, = main.documents
    pid = js("document.querySelector('[data-pid]').dataset.pid")
    main.ollama_service.stream_translate = delayed
    with httpx.Client(base_url=url, trust_env=False, timeout=30) as client, ThreadPoolExecutor(1) as pool:
        try:
            js("document.querySelector('[data-pid]').click()")
            assert entered.wait(5)
            book = next(b for b in client.get("/api/library").json() if b["filename"] == "book.pdf")
            second = client.post(f"/api/library/{book['document_id']}/open").json()["document_id"]
            service = main.documents[second]["paragraphs"]
            shared = pool.submit(client.post, f"/api/document/{second}/translate/stream", json={"paragraph_id": pid})
            wait(lambda: any(len(jobs) == 2 for jobs in list(service.listeners.values())))
            click("#return-library")
            check("document.querySelectorAll('.library-card').length === 2")
            assert not release.is_set() and not shared.done()
            wait(lambda: first not in main.documents)
        finally:
            release.set()
            main.ollama_service.stream_translate = generate
        assert "Synthetic translation." in shared.result(timeout=5).text
        client.post(f"/api/document/{second}/release")
    in_library(2)
    open_book()
    on_page("۲")
    shows("Synthetic translation.")
    click("#return-library")
    in_library(2)
    print("immediate return during a shared translation OK", flush=True)


if __name__ == "__main__":
    part = sys.argv[1] if len(sys.argv) > 1 else "all"
    if part not in ("all", "persistence", "fixes"):
        sys.exit("Unknown part: " + part)
    delete_errors.clear()
    if part != "fixes":
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
            folder = Path(temp)
            for step in range(3):
                requests.clear()
                if step == 2:
                    for copy in (folder / "uploads").glob("*.docx"):
                        copy.unlink()
                run(folder, scenario, f"profile-{step}")
    if part != "persistence":
        fail_list.clear()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
            run(Path(temp), fixes)
