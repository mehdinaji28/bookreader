"""Run python backend/tests/browser_pdf_tables.py after building frontend/dist.
Requires Chrome (or TEST_CHROME), like browser_memory. Fake model, synthetic PDF,
temporary storage. Set SHOTS to a folder to save screenshots.
"""
import asyncio
import base64
import json
import os
from pathlib import Path
import tempfile
import time

import fitz

from browser_memory import browser_tools, main, run, wait
from pdf_fixtures import draw_pdf, make_pdf, shaded_table

PROSE = "Small tools can still be useful to many people at work."
NEXT = "The third page is translated before the reader opens it."
targets = []
slow = []  # While it holds an item, the model does not finish the third page.
abandoned = []


async def translate(text, *args, usage, table_keys=None, **kw):
    targets.append(text)
    usage.model = "qwen3:4b-instruct"
    try:
        while slow and text == NEXT:
            await asyncio.sleep(.05)
    except (asyncio.CancelledError, GeneratorExit):
        abandoned.append(text)
        raise
    if table_keys:
        yield json.dumps({key: "سلول " + value for key, value in json.loads(text).items()}, ensure_ascii=False)
    else:
        yield "ترجمهٔ آزمایشی."  # The model lost the marker.
    usage.finish({"done_reason": "stop"})


def draw(page):
    page.insert_text((50, 80), PROSE, fontsize=12)
    page.insert_text((50 + fitz.get_text_length(PROSE, fontsize=12), 74), "26", fontsize=8, fontname="hebo")
    page.insert_text((50, 130), "42", fontsize=12)
    end = shaded_table(page, 160)
    page.insert_text((50, end + 40), "The last paragraph closes this page.", fontsize=12)


def button(label):
    return f"Array.from(document.querySelectorAll('button')).find(b => b.innerText.trim() === '{label}').click()"


def scenario(ws, url, path):
    send, js, check = browser_tools(ws)
    main.ollama_service.stream_translate = translate
    path = draw_pdf(path.parent, draw, "tables.pdf")

    def shot(name):
        if folder := os.environ.get("SHOTS"):
            Path(folder, name + ".png").write_bytes(base64.b64decode(send("Page.captureScreenshot")["data"]))

    def upload(file, count):
        send("Page.navigate", url=url)
        time.sleep(.35)
        check("!!document.querySelector('input[type=file]')")
        node = send("DOM.getDocument")["root"]["nodeId"]
        target = send("DOM.querySelector", nodeId=node, selector="input[type=file]")["nodeId"]
        send("DOM.setFileInputFiles", nodeId=target, files=[str(file)])
        check(f"document.querySelectorAll('[data-pid]').length === {count}")

    upload(path, 4)
    # A PDF opens beside its page image. The text view shows the extracted source.
    js(button("متن"))
    check("!!document.querySelector('.origin table')")
    grid = """Array.from(document.querySelectorAll('.origin .pdf-table table')).map(t =>
      Array.from(t.rows).map(r => Array.from(r.cells).map(c => c.innerText.replace(/\\s+/g, ' ').trim())))"""
    assert js(grid) == [[["Category", "Old way", "New way"],
                         ["Modeling and training", "Needs skill to train a model", "Skill is optional"],
                         ["Dataset", "More about features", "Less about features"],
                         ["Speed tuning", "Useful", "Very useful"]]], js(grid)
    assert js("document.querySelector('.origin').innerText.trim()") == PROSE + "²⁶"
    # A bare number is shown as it is, with no way to send it to the model.
    assert not js("document.querySelectorAll('[data-pid]')[1].querySelectorAll('button').length")
    print("complete table and raised marker in the source OK", flush=True)

    js(button("ترجمهٔ صفحه"))
    done = "document.querySelectorAll('.destination .pdf-table table tr').length === 4"
    check(done)
    check("document.querySelectorAll('.destination')[3]?.innerText.includes('ترجمهٔ آزمایشی.')")
    assert len(targets) == 3 and targets[0] == PROSE + "²⁶" and "42" not in targets, targets
    first = "document.querySelector('[data-pid] .destination .reading-fa').innerText.trim()"
    assert js(first) == "ترجمهٔ آزمایشی.²⁶", ascii(js(first))
    check("document.body.innerText.includes('ویرایش صفحه')")  # The page counts as complete.
    shot("text")
    print("one request per block, marker restored, page complete OK", flush=True)

    js(button("تصویر صفحه"))
    check("!!document.querySelector('[data-mark]')")
    check(done)
    assert js(first) == "ترجمهٔ آزمایشی.²⁶"
    assert js("document.body.innerText.split('ترجمهٔ آزمایشی.').length - 1") == 2
    assert js("document.querySelectorAll('.destination .pdf-table td, .destination .pdf-table th').length") == 12
    shot("image")
    assert len(targets) == 3
    print("same result beside the page image OK", flush=True)

    upload(make_pdf(path.parent, [[(50, 100, PROSE)], [(50, 100, "* * *")], [(50, 100, NEXT)]], "divider.pdf"), 1)
    targets.clear()
    slow.append(1)
    switch = "document.querySelector('[role=switch]')"
    if js(switch + ".getAttribute('aria-checked')") != "true":
        js(switch + ".click()")
    time.sleep(.5)
    assert not targets  # The first page is not translated yet, so nothing runs ahead of it.
    js("document.querySelector('button[aria-label*=بعد]').click()")
    check("document.getElementById('page-number').value === '۲' && document.body.innerText.includes('* * *')")
    wait(lambda: targets == [NEXT])
    js(switch + ".click()")  # The reader changes their mind while the model works.
    wait(lambda: abandoned == [NEXT])
    slow.clear()
    # Background work never resumes what the reader stopped. The page button does.
    js("document.querySelector('button[aria-label*=بعد]').click()")
    check("document.getElementById('page-number').value === '۳' && document.body.innerText.includes('ادامهٔ صفحه')")
    js(button("ادامهٔ صفحه"))
    check("document.body.innerText.includes('ترجمهٔ آزمایشی.')")
    assert targets == [NEXT] * 2, targets
    print("next page prepared from a page without letters, stop frees the model OK", flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        run(Path(temp), scenario)
