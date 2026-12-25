"""Run python backend/tests/browser_library.py after building frontend/dist.
Requires Chrome (or TEST_CHROME) and the same dependencies as browser_memory.
"""
import asyncio
from pathlib import Path
import tempfile

from fastapi.responses import JSONResponse

from browser_memory import browser_tools, run, main, calls, delete_errors, ROOT

saved = {}
requests = []
fail_list = [True]


@main.app.middleware("http")
async def simulate(request, call_next):
    requests.append(request.url.path)
    if request.url.path == "/api/library" and request.query_params.get("language") == "de":
        await asyncio.sleep(.4)
    if request.url.path == "/api/library" and fail_list:
        await asyncio.sleep(.8)
        fail_list.clear()
        return JSONResponse({"detail": "test-offline"}, status_code=503)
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
        for attempt in range(2):
            click(".library-delete")
            click("[role=alertdialog] button")
            if not attempt:
                check("document.body.innerText.includes('test-409')")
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


if __name__ == "__main__":
    delete_errors.clear()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        folder = Path(temp)
        for step in range(3):
            requests.clear()
            if step == 2:
                for copy in (folder / "uploads").glob("*.docx"):
                    copy.unlink()
            run(folder, scenario, f"profile-{step}")
