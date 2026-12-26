"""Run python backend/tests/browser_book_page.py after building frontend/dist.
Requires Chrome (or TEST_CHROME), like browser_memory. Fake model, synthetic PDF,
temporary storage. Add one part (bar, menu, sheet, spread, states, narrow) to run it
alone; the parts can run side by side. Set SHOTS to a folder to save screenshots.
"""
import asyncio
import base64
import json
import os
from pathlib import Path
import sys
import tempfile
import time

from fastapi.responses import JSONResponse
import fitz
import httpx

from browser_memory import browser_tools, main, run, wait
from pdf_fixtures import shaded_table

HEADING = "The Quiet Hours"
SHORT = "A short line stands alone."
LONG = ["Every translator knows the hour before dawn, when the house is still and",
        "the sentence finally gives way. The words on the page are not a code to be",
        "broken; they are a voice to be carried across. A good translation does not",
        "announce itself, and the reader never sees the work behind it."]
SHARED = ["The last sentence of this page is much longer than the others and it keeps",
          "going past the bottom edge because the author did not want to stop, so it"]
REST = "continues on the next page and only ends there."
NEXT = "The second page has one more paragraph of its own."
FOURTH = "The fourth page is short."
FIFTH = "The fifth page is short too."
SIXTH = "The sixth page closes the book."
FA = "هر مترجمی آن ساعتِ پیش از سپیده را می‌شناسد؛ وقتی خانه ساکت است و جمله بالاخره تن می‌دهد. "
OLLAMA_DOWN = "ارتباط با Ollama برقرار نشد. اجرای ollama serve را بررسی کنید."

asked = []  # the text of every translation request that reached the model
abandoned = []  # requests that were cancelled while the model worked
slow = []  # a request whose text contains an item sends half and waits
refining = []  # drafts the model started to refine
down = []  # while it holds an item, Ollama cannot be reached
replies = {}  # path ending → "gate" (wait), an int (fail with this status)


def book(folder):
    path = folder / "quiet.pdf"
    with fitz.open() as doc:
        def page(*texts):
            sheet = doc.new_page(width=600, height=800)
            for y, text, size in texts:
                sheet.insert_text((50, y), text, fontsize=size)
            return sheet
        first = page((70, HEADING, 20), (115, SHORT, 12),
                     *((150 + 15 * i, line, 12) for i, line in enumerate(LONG)), (235, "26", 12))
        shaded_table(first, 260)
        for i, line in enumerate(SHARED):
            first.insert_text((50, 735 + 15 * i), line, fontsize=12)
        page((60, REST, 12), (100, NEXT, 12))
        blank = page()
        pix = fitz.Pixmap(fitz.csRGB, (0, 0, 10, 10), False)
        pix.clear_with(120)
        blank.insert_image((150, 200, 450, 500), pixmap=pix)
        page((60, FOURTH, 12))
        page((60, FIFTH, 12))
        page((60, SIXTH, 12))
        doc.save(path)
    return path


async def translate(text, *args, usage, table_keys=None, **kw):
    asked.append(text)
    usage.model = "qwen3:4b-instruct"
    if down:
        raise httpx.ConnectError("refused")
    try:
        if any(part in text for part in slow):
            yield "نیمهٔ اول "
        while any(part in text for part in slow):
            # A real model keeps sending. A silent stream may not reach the browser at
            # all here: something on Windows holds back the first chunks of a response.
            yield " "
            await asyncio.sleep(.05)
    except (asyncio.CancelledError, GeneratorExit):
        abandoned.append(text)
        raise
    if table_keys:
        yield json.dumps({key: "سلول " + value for key, value in json.loads(text).items()}, ensure_ascii=False)
    else:
        yield "تیتر آرام" if text == HEADING else "بند کوتاه." if text == SHORT else FA * max(1, len(text) // 90)
    usage.finish({"done_reason": "stop"})


async def refine(text, draft, *args, **kwargs):
    if down:
        raise httpx.ConnectError("refused")
    refining.append(draft)
    try:
        while "refine" in slow:
            await asyncio.sleep(.05)
    except asyncio.CancelledError:
        abandoned.append("refine")
        raise
    return "روان: " + draft


class Interfere:
    """Holds or fails chosen requests. Not `@app.middleware("http")`, see FailTwice."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        for ending in list(replies):
            if scope["type"] == "http" and scope["path"].endswith(ending):
                while replies.get(ending) == "gate":
                    await asyncio.sleep(.05)
                answer = replies.get(ending)  # a held request may fail in the end
                if isinstance(answer, int):
                    return await JSONResponse({"detail": "test-failure"}, status_code=answer)(scope, receive, send)
        await self.app(scope, receive, send)


main.app.add_middleware(Interfere)


class Browser:
    """One tab with the synthetic book, and what a reader does in it."""

    def __init__(self, ws, url, path):
        self.send, self.js, self.check = browser_tools(ws)
        main.ollama_service.stream_translate = translate
        main.ollama_service.refine_translation = refine
        self.url = url
        self.path = book(path.parent)
        self.open()

    def open(self, count=6):
        self.send("Page.navigate", url=self.url)
        time.sleep(.35)
        self.check("!!document.querySelector('input[type=file]')")
        node = self.send("DOM.getDocument")["root"]["nodeId"]
        target = self.send("DOM.querySelector", nodeId=node, selector="input[type=file]")["nodeId"]
        self.send("DOM.setFileInputFiles", nodeId=target, files=[str(self.path)])
        self.rows(count)
        self.js("navigator.clipboard.writeText = async text => { window.copied = text; }")

    def rows(self, count):
        self.check(f"document.querySelectorAll('[data-pid]').length === {count}")

    def find(self, label, root="document"):
        """A visible, enabled button by its exact text or accessible name."""
        return (f"Array.from({root}?.querySelectorAll('button, [role=menuitem]') || []).find(b => b.checkVisibility()"
                f" && !b.disabled && b.getAttribute('aria-disabled') !== 'true'"
                f" && (b.innerText.trim().split('\\n')[0] === '{label}' || b.getAttribute('aria-label') === '{label}'))")

    def press(self, label, root="document"):
        self.check(f"!!({self.find(label, root)})")
        self.js(f"({self.find(label, root)}).click()")

    def click(self, selector, index=0):
        """A real mouse click in the middle of an element."""
        x, y = self.js(f"""(() => {{const e = document.querySelectorAll({json.dumps(selector)})[{index}];
            e.scrollIntoView({{block: 'nearest'}}); const r = e.getBoundingClientRect();
            return [r.x + r.width / 2, r.y + r.height / 2]}})()""")
        for kind in ("mousePressed", "mouseReleased"):
            self.send("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)

    def key(self, name, code=None, text=None, **more):
        numbers = {"Tab": 9, "Enter": 13, "Escape": 27, "ArrowUp": 38, "ArrowDown": 40}
        text = {"Enter": "\r"}.get(name, text)
        extra = {"text": text} if text else {}
        self.send("Input.dispatchKeyEvent", type="keyDown", key=name, code=code or name,
                  windowsVirtualKeyCode=numbers.get(name, 0), **extra, **more)
        self.send("Input.dispatchKeyEvent", type="keyUp", key=name, code=code or name,
                  windowsVirtualKeyCode=numbers.get(name, 0), **more)

    def page(self, number):
        """Go to a page through the number box in the bar."""
        self.js(f"""(() => {{const box = document.getElementById('page-number'); box.focus();
            Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(box, '{number}');
            box.dispatchEvent(new Event('input', {{bubbles: true}}))}})()""")
        self.js("document.getElementById('page-number').form.requestSubmit()")
        persian = str(number).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))
        self.check(f"document.getElementById('page-number').value === '{persian}'")

    def mode(self, name):
        self.press(name)
        self.check(f"({self.find(name)}).getAttribute('aria-pressed') === 'true'")
        time.sleep(.15)

    def says(self, text, selector="body"):
        self.check(f"document.querySelector({json.dumps(selector)})?.innerText.replace(/\\s+/g, ' ')"
                   f".includes({json.dumps(text, ensure_ascii=False)})")

    def silent(self, text, selector="body"):
        assert not self.js(f"!!document.querySelector({json.dumps(selector)})?.innerText.replace(/\\s+/g, ' ')"
                           f".includes({json.dumps(text, ensure_ascii=False)})"), ascii(text)

    def done(self):
        self.says("ترجمه کامل شد", ".dock")

    def type_in(self, index, text):
        self.js(f"""(() => {{const t = document.querySelectorAll('.book-rows textarea')[{index}];
            Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(t, '{text}');
            t.dispatchEvent(new Event('input', {{bubbles: true}}))}})()""")

    def size(self, width, height=900):
        self.send("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=False)
        self.check(f"innerWidth === {width}")
        time.sleep(.25)

    def dark(self, on):
        if self.js("document.documentElement.classList.contains('dark')") != on:
            self.js("document.querySelector('header button[title*=حالت]').click()")
        self.check(f"document.documentElement.classList.contains('dark') === {str(on).lower()}")

    def shot(self, name):
        if folder := os.environ.get("SHOTS"):
            data = self.send("Page.captureScreenshot")["data"]
            Path(folder, name + ".png").write_bytes(base64.b64decode(data))

    def tops(self):
        return self.js("Array.from(document.querySelectorAll('[data-pid]')).map(r => r.getBoundingClientRect().top)")

    def strips(self):
        return self.js("Array.from(document.querySelectorAll('.pair-tools')).filter(t => t.checkVisibility()).length")


# The visible tool strip never touches the box of a visible line of text, and it is
# inside the scrolling part of the sheet.
STRIP_CLEAR = """(() => {
  const strip = Array.from(document.querySelectorAll('.pair-tools')).find(t => t.checkVisibility());
  if (!strip) return 'no strip';
  const s = strip.getBoundingClientRect(), view = document.querySelector('.book-rows').getBoundingClientRect();
  if (s.top < view.top - 1 || s.bottom > view.bottom + 1 || s.left < view.left - 1 || s.right > view.right + 1)
    return 'outside ' + [s.top, view.top, s.bottom, view.bottom, s.left, view.left, s.right, view.right];
  for (const cell of document.querySelectorAll('.cell')) {
    const range = document.createRange(); range.selectNodeContents(cell);
    for (const r of range.getClientRects())
      if (r.width && r.left < s.right && r.right > s.left && r.top < s.bottom && r.bottom > s.top)
        return 'covers ' + cell.innerText.slice(0, 30);
  }
  return 'clear';
})()"""


def bar(ws, url, path):
    b = Browser(ws, url, path)
    b.check("!!document.querySelector('.dock')")
    inside = """['.primary', 'progress', '#page-number', '[role=switch]', '#open-chat'].map(s =>
        document.querySelectorAll(s).length === 1 && !!document.querySelector('.dock ' + s))"""
    places = []
    for name in ("کنار هم", "یک‌درمیان", "فقط ترجمه"):
        b.mode(name)
        assert b.js(inside) == [True] * 5, b.js(inside)
        places.append(b.js("""['#page-number', '.primary', '#open-chat'].map(s => {
            const r = document.querySelector(s).getBoundingClientRect(); return [r.x, r.y]})"""))
    assert places[0] == places[1] == places[2], places
    b.mode("کنار هم")
    # The choice between page image and text sits next to the reading modes.
    top = "document.querySelector('.reader-top')"
    assert b.js(f"['تصویر صفحه', 'متن'].every(t => {top}.innerText.includes(t))")
    b.press("متن")
    b.check("!document.querySelector('.pdf-frame') && !!document.querySelector('.origin')")
    b.press("تصویر صفحه")
    b.press("نمایش کل صفحه")
    b.check("!!document.querySelector('.pdf-frame') && document.querySelector('[aria-label=\"نمایش کل صفحه\"]').ariaPressed === 'true'")
    print("one bar, same place in every mode OK", flush=True)

    b.says("۰ از ۵ بند", ".dock")
    slow.append("Every translator")
    b.press("ترجمهٔ صفحه")
    b.says("بند ۳ از ۵ در حال ترجمه", ".dock")
    b.says("توقف", ".dock .primary")
    b.click(".book-rows [data-pid]")
    b.check("document.querySelectorAll('[data-pid]')[0].classList.contains('active')")
    b.js("document.querySelector('.locate-running').click()")
    b.check("document.querySelectorAll('[data-pid]')[2].classList.contains('active')")
    b.press("توقف")
    wait(lambda: abandoned and LONG[0] in abandoned[0])
    b.says("متوقف · ۲ از ۵ بند", ".dock")
    slow.clear()
    b.press("ادامهٔ صفحه")
    b.done()
    b.check("!document.querySelector('.dock .primary') && !document.querySelector('.dock progress')")
    print("translate, stop and resume from the bar OK", flush=True)

    # Work the reader no longer wants leaves the model queue.
    switch = "document.querySelector('[role=switch]').click()"
    abandoned.clear()
    asked.clear()
    slow[:] = [NEXT]
    b.js(switch)
    wait(lambda: NEXT in asked)
    b.says("صفحهٔ ۲ در حال ترجمه", ".dock")
    b.js(switch)
    wait(lambda: abandoned == [NEXT])
    b.page(4)
    b.press("ترجمهٔ صفحه")
    b.done()
    slow[:] = [FIFTH]
    b.js(switch)
    wait(lambda: FIFTH in asked)
    b.page(1)
    wait(lambda: abandoned == [NEXT, FIFTH])
    b.js(switch)
    b.page(6)
    slow[:] = [SIXTH]
    b.press("ترجمهٔ صفحه")
    wait(lambda: SIXTH in asked)
    b.says("نیمهٔ اول", ".book-rows")
    b.js("document.querySelector('#return-library').click()")
    b.check("!!document.querySelector('.library-card')")
    wait(lambda: abandoned == [NEXT, FIFTH, SIXTH] and not main.documents)
    slow.clear()
    print("switching off, another page and the library free the model OK", flush=True)

    b.open(1)  # The book opens at the last page read.
    b.page(1)
    b.done()
    b.click("[data-pid]", 1)
    b.press("ویرایش")
    b.check("!!document.querySelector('dialog textarea')")
    b.js("document.querySelector('dialog textarea').focus()")
    b.send("Input.insertText", text="ناتمام ")
    b.js("document.querySelector('button[aria-label*=بعد]').click()")
    b.rows(2)
    b.js("document.querySelector('button[aria-label*=قبل]').click()")
    b.check("document.querySelector('dialog textarea')?.value.includes('ناتمام')")
    print("an unsaved edit survives a visit to another page OK", flush=True)


def menu(ws, url, path):
    b = Browser(ws, url, path)
    items = "Array.from(document.querySelectorAll('[role=menuitem]'))"
    state = items + ".map(i => [i.innerText.split('\\n')[0].trim(), i.getAttribute('aria-disabled') === 'true'])"
    names = ["کپی ترجمهٔ صفحه", "ویرایش صفحه", "روان‌سازی صفحه", "ترجمهٔ دوبارهٔ صفحه…"]
    trigger = "document.querySelector('.reader-top [aria-haspopup=menu]')"

    def opened(yes):
        b.check(f"!!document.querySelector('.reader-top [role=menu]') === {str(yes).lower()}")

    def choose(label):
        b.press("کارهای صفحه")
        b.press(label, "document.querySelector('.reader-top [role=menu]')")
        opened(False)

    b.press("کارهای صفحه")
    opened(True)
    assert b.js(state) == [[name, True] for name in names], ascii(b.js(state))
    b.says("پس از کامل شدن ترجمهٔ صفحه فعال می‌شوند", "[role=menu]")
    b.js(items + "[1].click()")  # An unavailable action does nothing.
    opened(True)
    b.key("Escape")
    opened(False)
    b.click("[data-pid]", 1)
    b.says("بند کوتاه.", ".book-rows")
    b.says("۱ از ۵ بند", ".dock")
    b.press("کارهای صفحه")
    assert b.js(state) == [[name, i > 0] for i, name in enumerate(names)]
    b.shot("menu-partial")
    b.key("Escape")
    print("actions wait for a complete page and say why OK", flush=True)

    # Escape in the menu closes the menu and leaves the running translation alone.
    slow.append("Every translator")
    b.press("ترجمهٔ صفحه")
    b.says("بند ۳ از ۵ در حال ترجمه", ".dock")
    b.js(trigger + ".focus()")
    b.key("Enter")
    opened(True)
    b.check("document.activeElement.getAttribute('role') === 'menuitem'")
    b.key("Escape")
    opened(False)
    assert b.js("document.activeElement === " + trigger)
    time.sleep(.5)
    assert not abandoned
    slow.clear()
    b.done()
    b.key("ArrowDown")
    opened(True)
    b.check(items + "[0] === document.activeElement")
    for name, index in (("ArrowDown", 1), ("ArrowDown", 2), ("ArrowUp", 1), ("ArrowUp", 0), ("ArrowUp", 3)):
        b.key(name)
        assert b.js(items + ".indexOf(document.activeElement)") == index
    b.shot("menu")
    b.key("Tab")
    opened(False)
    print("menu by keyboard, Escape keeps the translation OK", flush=True)

    choose("کپی ترجمهٔ صفحه")
    b.check("window.copied?.startsWith('تیتر آرام\\n\\nبند کوتاه.\\n\\n')")
    b.says("کپی شد", ".dock")
    b.check("!document.querySelector('.dock').innerText.includes('کپی شد')")  # A short notice goes away.
    choose("ویرایش صفحه")
    b.check("document.querySelectorAll('.book-rows textarea').length === 4")
    b.says("ذخیرهٔ همه", ".dock .primary")
    b.says("۴ بند در حال ویرایش", ".dock")
    b.press("کارهای صفحه")
    assert b.js(state) == [[name, i > 0] for i, name in enumerate(names)]
    b.key("Escape")
    b.type_in(0, "")
    b.check("document.querySelector('.dock .primary').disabled")
    b.type_in(0, "تیتر من")
    b.type_in(1, "بند من")
    replies["/versions"] = 409
    b.press("ذخیرهٔ همه")
    b.says("test-failure", ".book-rows")
    assert b.js("Array.from(document.querySelectorAll('.book-rows textarea')).slice(0, 2).map(t => t.value)") == [
        "تیتر من", "بند من"]
    replies.clear()
    b.press("ذخیرهٔ همه")
    b.done()
    b.check("!document.querySelector('.book-rows textarea')")
    b.says("تیتر من", ".book-rows")
    b.says("بند من", ".book-rows")
    print("copy, edit the page, failed save keeps the text OK", flush=True)

    slow.append("refine")
    choose("روان‌سازی صفحه")
    b.says("در حال روان‌سازی", ".dock")
    wait(lambda: refining)
    b.press("توقف")
    b.done()
    wait(lambda: "refine" in abandoned)  # The model is free before anything else starts.
    slow.clear()
    b.silent("روان:", ".book-rows")
    choose("روان‌سازی صفحه")
    b.check("document.querySelector('.book-rows').innerText.split('روان:').length === 3")
    b.done()
    b.says("تیتر من", ".book-rows")  # An edited paragraph is kept.
    b.silent("روان: تیتر من", ".book-rows")
    before = len(asked)
    choose("ترجمهٔ دوبارهٔ صفحه…")
    b.press("انصراف", "document.querySelector('[role=alertdialog]')")
    time.sleep(.3)
    assert len(asked) == before
    choose("ترجمهٔ دوبارهٔ صفحه…")
    b.press("ترجمهٔ دوباره", "document.querySelector('[role=alertdialog]')")
    b.says("تیتر آرام", ".book-rows")
    b.done()
    b.silent("تیتر من", ".book-rows")
    assert len(asked) == before + 5
    print("refine, stop and translate again with confirmation OK", flush=True)


def sheet(ws, url, path):
    b = Browser(ws, url, path)
    b.press("ترجمهٔ صفحه")
    b.done()
    for name, code in (("یک‌درمیان", "inter"), ("فقط ترجمه", "only")):
        b.mode(name)
        lines = b.js("""Array.from(document.querySelectorAll('.pair')).flatMap(p => [p, ...p.querySelectorAll('.cell')])
            .some(e => ['Top', 'Bottom', 'Left', 'Right'].some(s => parseFloat(getComputedStyle(e)['border' + s + 'Width'])))""")
        assert not lines
        assert b.js("document.querySelectorAll('.sheet').length") == 1
        assert b.js("document.querySelector('.sheet-folio').innerText.trim()") == "۱"
        head = "متن اصلی و ترجمهٔ فارسی" if code == "inter" else "ترجمهٔ فارسی"
        assert b.js("document.querySelector('.sheet-head').innerText.trim()") == head
        assert b.js("!!document.querySelector('.origin')") == (code == "inter")
        assert b.js("document.querySelector('.sheet').offsetWidth") == 820
        b.js("document.querySelector('.book-rows').scrollTop = 0")
        for i in (1, 2, 5, 0):  # one line, long, last and first
            b.click("[data-pid]", i)
            b.check(f"document.querySelectorAll('[data-pid]')[{i}].classList.contains('active')")
            assert b.strips() == 1, (code, i, b.strips())
            wait(lambda: b.js(STRIP_CLEAR) == "clear" or print(ascii(b.js(STRIP_CLEAR))))
        b.js("document.activeElement.blur()")
        # The text stands still, whichever paragraph is selected.
        start = b.tops()
        for i in (3, 1, 2):
            b.js(f"document.querySelectorAll('[data-pid]')[{i}].click()")
            b.check(f"document.querySelectorAll('[data-pid]')[{i}].classList.contains('active')")
            time.sleep(.1)
            assert b.tops() == start, (code, i)
        b.shot("sheet-" + code)
    # A short window: the tools of the last paragraph are still inside the sheet.
    b.size(1440, 520)
    for i in (5, 1):
        b.click("[data-pid]", i)
        b.check(f"document.querySelectorAll('[data-pid]')[{i}].classList.contains('active')")
        wait(lambda: b.js(STRIP_CLEAR) == "clear" or print(ascii(b.js(STRIP_CLEAR))))
    b.size(1440)
    print("continuous sheet, one tool strip beside the text OK", flush=True)

    strip = "document.querySelector('.pair.active .pair-tools')"
    labels = f"Array.from({strip}.querySelectorAll('button')).map(x => x.innerText.trim())"
    b.click("[data-pid]", 1)
    b.check(f"{strip}?.innerText.includes('ویرایش')")
    assert b.js(labels) == ["ویرایش", "روان‌تر", "کپی", "از اول"], ascii(b.js(labels))
    b.press("کپی ترجمهٔ بند", strip)
    b.check("window.copied === 'بند کوتاه.'")
    b.press("روان‌تر کن", strip)
    b.says("روان: بند کوتاه.", ".pair.active")
    b.says("روان‌شده", ".pair.active .pair-tools")
    assert b.js(labels) == ["برگردان", "ویرایش", "روان‌تر", "کپی", "از اول"]
    wait(lambda: b.js(STRIP_CLEAR) == "clear")
    b.shot("sheet-refined")
    b.press("برگردان", strip)
    b.check("!document.querySelector('.pair.active').innerText.includes('روان: ')")
    print("copy, refine and undo by mouse OK", flush=True)

    # The same with the keyboard only: Tab reaches the paragraph, then its tools.
    def focused():
        return b.js("(document.activeElement.getAttribute('aria-label') || '') + '|' + document.activeElement.innerText.trim()")

    def tab_to(label):
        for _ in range(8):
            b.key("Tab")
            if label in focused():
                return
        raise AssertionError(ascii((label, focused())))

    b.js("document.querySelectorAll('[data-pid]')[0].focus()")
    tab_to("بند ۲")
    b.check("document.querySelectorAll('[data-pid]')[1].classList.contains('active')")
    outline = b.js("getComputedStyle(document.activeElement).outlineStyle + getComputedStyle(document.activeElement).outlineWidth")
    assert outline == "solid2px", outline
    b.shot("sheet-focus")
    tab_to("روان‌تر")
    b.key("Enter")
    b.says("روان: بند کوتاه.", ".pair.active")
    assert b.js("document.activeElement.matches('.pair.active')")  # Focus stays on the paragraph.
    tab_to("برگردان")
    b.key("Enter")
    b.check("!document.querySelector('.pair.active').innerText.includes('روان: ')")
    tab_to("ویرایش")
    b.key("Enter")
    b.check("document.activeElement.matches('dialog textarea') || !!document.querySelector('dialog textarea')")
    b.js("document.querySelector('dialog textarea').select()")
    b.js("document.querySelector('dialog textarea').focus()")
    b.send("Input.insertText", text="ویرایش من")
    b.press("ذخیرهٔ ویرایش")
    b.says("ویرایش من", ".pair.active")
    b.says("ویرایش‌شده", ".pair.active .pair-tools")
    b.check("document.activeElement.matches('.pair.active')")
    before = len(asked)
    tab_to("از اول")
    b.key("Enter")
    b.press("ترجمهٔ دوباره", "document.querySelector('[role=alertdialog]')")
    b.says("بند کوتاه.", ".pair.active")
    wait(lambda: len(asked) == before + 1)
    print("the same tools by keyboard OK", flush=True)

    # Text without letters never goes to the model: only edit and copy once it is edited.
    from services.translation_repository import TranslationKey, Version
    doc = next(iter(main.documents.values()))
    number = next(p for p in doc["paragraph_index"].page(1) if p.text == "26")
    doc["translations"].save(TranslationKey.for_paragraph(number, "fa"), Version("۲۶", "edited"), expected=0)
    b.open()
    b.mode("فقط ترجمه")
    b.click("[data-pid]", 3)
    b.check(f"{strip}?.innerText.includes('کپی')")
    assert b.js(labels) == ["ویرایش", "کپی"], ascii(b.js(labels))
    # The column width of the Aa menu still sets the sheet.
    b.press("تنظیمات متن")
    b.js("""(() => {const s = document.getElementById('read-width');
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(s, 0);
        s.dispatchEvent(new Event('input', {bubbles: true}))})()""")
    b.check("document.querySelector('.sheet').offsetWidth === 660")
    print("text without letters and column width OK", flush=True)


def spread(ws, url, path):
    b = Browser(ws, url, path)
    b.press("ترجمهٔ صفحه")
    b.done()
    boxes = """Array.from(document.querySelectorAll('.sheet')).map(s => {
        const r = s.getBoundingClientRect(); return [r.top, r.bottom, r.width].map(Math.round)})"""
    left, right = b.js(boxes)
    assert left[:2] == right[:2] and abs(left[2] - right[2]) <= 1, (left, right)
    assert b.js("""(() => {const [a, c] = Array.from(document.querySelectorAll('.sheet')).map(s => s.getBoundingClientRect());
        return Math.abs(a.right - c.left) < 1.5})()""")  # The two pages meet at the spine.
    b.shot("spread-image")
    b.click("[data-pid]", 2)
    b.check("document.querySelectorAll('.pdf-hit')[2].dataset.mark === 'reading'")
    colour = "getComputedStyle(document.querySelector('.pdf-hit[data-mark=reading] span')).backgroundColor"
    assert b.js(colour) == "rgba(48, 137, 245, 0.18)", b.js(colour)
    b.click(".pdf-hit span", 0)
    b.check("document.querySelectorAll('[data-pid]')[0].classList.contains('active')")
    assert b.strips() == 1
    b.shot("spread-image-selected")

    # The tools stay at the outer edge of the translation when the pages change places.
    side = """(() => {const t = document.querySelector('.pair.active .pair-tools').getBoundingClientRect();
        const c = document.querySelector('.pair.active .destination').getBoundingClientRect();
        const book = document.querySelector('.book-shell').getBoundingClientRect();
        const outer = c.x + c.width / 2 > book.x + book.width / 2 ? 'right' : 'left';
        return [outer, t.x + t.width / 2 > c.x + c.width / 2 ? 'right' : 'left']})()"""
    for view in ("تصویر صفحه", "متن"):
        b.press(view)
        for swapped in ("right", "left"):
            b.click("[data-pid] .destination", 1)
            b.check("document.querySelectorAll('[data-pid]')[1].classList.contains('active')")
            wait(lambda: b.js(side) == [swapped, swapped] or print(view.encode(), b.js(side)))
            wait(lambda: b.js(STRIP_CLEAR) == "clear" or print(ascii(b.js(STRIP_CLEAR))))
            if view == "متن":
                pairs = b.js("""Array.from(document.querySelectorAll('.pair')).map(p =>
                    [p.querySelector('.origin'), p.querySelector('.destination')].map(c => c.getBoundingClientRect().top))""")
                assert len(pairs) == 6 and all(a == c for a, c in pairs), pairs
                assert b.js("document.querySelectorAll('.sheet-head span').length") == 2
                assert b.js("document.querySelectorAll('.origin table tr').length") == 4
                assert b.js("document.querySelectorAll('.destination table tr').length") == 4
            b.shot("spread-%s-%s" % ("text" if view == "متن" else "image", swapped))
            b.press("جابه‌جایی برگه‌ها")
    print("two level pages, image selection, tools at the outer edge OK", flush=True)

    # The paragraph that crosses the page edge, there and back, in both views.
    for view in ("متن", "تصویر صفحه"):
        b.press(view)
        b.press("ادامه در صفحهٔ ۲")
        b.rows(2)
        b.check("document.querySelectorAll('[data-pid]')[0].classList.contains('active')")
        b.press("ادامه از صفحهٔ ۱")
        b.rows(6)
        b.check("document.querySelectorAll('[data-pid]')[5].classList.contains('active')")
        assert b.js("""(() => {const r = document.querySelector('.pair.active').getBoundingClientRect(),
            v = document.querySelector('.book-rows').getBoundingClientRect(); return r.top >= v.top && r.top < v.bottom})()""")
    photo = "getComputedStyle(document.querySelector('.photo')).filter"
    assert b.js(photo) == "none"
    b.dark(True)
    assert b.js(photo) == "brightness(0.84)", b.js(photo)
    b.shot("spread-image-dark")
    print("shared paragraph round trip, dark page image OK", flush=True)


def states(ws, url, path):
    b = Browser(ws, url, path)
    shell = ".book-shell"
    b.says("این صفحه هنوز ترجمه نشده است", ".sheet-hint")
    ghosts = "document.querySelectorAll('.pair .ghost').length"
    assert b.js(ghosts) == 4, b.js(ghosts)
    # An untranslated table keeps its own form where the original is not beside it.
    assert b.js("document.querySelectorAll('.destination table tr').length") == 4
    b.shot("state-todo")
    b.press("متن")
    b.check("!!document.querySelector('.origin table')")
    assert not b.js("!!document.querySelector('.destination table')")
    b.shot("state-todo-text")
    b.press("تصویر صفحه")
    b.press("ترجمهٔ جدول")
    b.check("document.querySelector('.destination table')?.innerText.includes('سلول')")
    b.check("!document.querySelector('.sheet-hint')")
    print("untranslated page and table OK", flush=True)

    slow.append("Every translator")
    b.press("ترجمهٔ صفحه")
    b.says("نیمهٔ اول", ".pair.running")
    assert b.js("document.querySelectorAll('.pair.running').length") == 1
    work = b.js("getComputedStyle(document.querySelector('.pair.running')).backgroundColor")
    assert work == "rgb(251, 243, 220)", work
    b.shot("state-running")
    b.press("توقف")
    third = "[data-pid]:nth-of-type(3)"
    b.says("متوقف شد", third + " .pair-state")
    b.check(f"!!({b.find('ادامه', f'document.querySelector({json.dumps(third)})')})")
    b.shot("state-stopped")
    slow.clear()
    down.append(1)
    b.js("document.activeElement.blur()")
    b.press("ادامه", f"document.querySelector('{third}')")
    b.says("ollama serve", third + " [role=alert]")
    assert b.js("document.querySelectorAll('[role=alert]').length") == 1
    b.says("ناتمام · ۳ از ۵ بند", ".dock")
    b.shot("state-failed")
    b.press("کارهای صفحه")
    b.press("کپی ترجمهٔ صفحه")
    b.check("window.copied?.includes('تیتر آرام')")
    assert "Ollama" not in b.js("window.copied") and "کامل نشد" not in b.js("window.copied")
    b.press("از اول", f"document.querySelector('{third}')")  # Nothing was saved, so there is nothing to confirm.
    b.says("ollama serve", third + " [role=alert]")
    down.clear()
    b.press("تلاش دوباره", f"document.querySelector('{third}')")
    b.says("خانه ساکت است", third)
    b.check("!document.querySelector('[role=alert]')")
    b.press("ادامهٔ صفحه") if b.js(f"!!({b.find('ادامهٔ صفحه')})") else b.press("ترجمهٔ صفحه")
    b.done()
    # A failed replacement keeps the saved text and says so.
    down.append(1)
    b.click("[data-pid]", 1)
    b.press("از اول", "document.querySelector('.pair.active')")
    b.press("ترجمهٔ دوباره", "document.querySelector('[role=alertdialog]')")
    b.says("متن قبلی حفظ شد", ".pair.active .pair-error")
    b.says("بند کوتاه.", ".pair.active")
    down.clear()
    b.press("تلاش دوباره", "document.querySelector('.pair.active')")
    b.done()
    b.check("!document.querySelector('[role=alert]')")
    print("running, stopped, failed and retried under the paragraph OK", flush=True)

    # Loading, a failed page and a page without text.
    replies["/paragraphs"] = "gate"
    b.js("document.querySelector('button[aria-label*=بعد]').click()")
    b.says("در حال دریافت متن", shell)
    b.says("در حال دریافت", ".dock")
    assert not b.js("!!document.querySelector('.dock .primary, [data-pid]')")
    b.shot("state-loading")
    replies.clear()
    b.rows(2)
    replies["/paragraphs"] = 500
    b.page(4)
    b.says("test-failure", ".reader-alert")
    b.says("صفحه دریافت نشد", shell)
    b.shot("state-page-failed")
    replies.clear()
    b.press("بازخوانی")
    b.rows(1)
    b.check("!document.querySelector('.reader-alert')")
    replies["/page/5"] = 500
    b.page(5)
    b.says("خطا در خواندن صفحه", ".reader-alert")
    replies.clear()
    b.press("تلاش دوباره برای دریافت صفحه")
    b.check("!document.querySelector('.reader-alert') && !!document.querySelector('.pdf-frame img')")
    b.page(3)
    b.says("در این صفحه متنی پیدا نشد", shell)
    b.says("تصویر صفحه را ببینید", shell)
    assert not b.js("!!document.querySelector('.dock .primary, .dock progress')")
    b.shot("state-empty")
    print("loading, failed page and page without text OK", flush=True)

    b.page(1)
    b.done()
    b.press("کارهای صفحه")
    b.press("ویرایش صفحه")
    b.check("document.querySelectorAll('.book-rows textarea').length === 4")
    assert b.js("Array.from(document.querySelectorAll('.book-rows label')).map(l => l.innerText.trim())") == [
        "بند ۱", "بند ۲", "بند ۳", "بند ۶"]
    b.shot("state-editing")
    b.type_in(1, "یک ویرایش")
    replies["/versions"] = 409
    b.press("ذخیرهٔ ویرایش", "document.querySelectorAll('[data-pid]')[1]")
    b.says("test-failure", "[data-pid]:nth-of-type(2) [role=alert]")
    replies.clear()
    b.press("ذخیرهٔ ویرایش", "document.querySelectorAll('[data-pid]')[1]")
    b.check("document.querySelectorAll('.book-rows textarea').length === 3")
    b.press("انصراف", "document.querySelectorAll('[data-pid]')[0]")
    b.check("document.querySelectorAll('.book-rows textarea').length === 2")
    print("editing the page OK", flush=True)

    # An interrupted paragraph offers no new translation while its text box is open:
    # that would raise the revision and leave the typed text without a way to be saved.
    second = "document.querySelectorAll('[data-pid]')[1]"
    labels = f"Array.from({second}.querySelectorAll('.pair-state button')).map(x => x.innerText.trim())"

    def close_editors():
        while b.js("!!document.querySelector('.book-rows textarea')"):
            left = b.js("document.querySelectorAll('.book-rows textarea').length")
            b.press("انصراف", "document.querySelector('.book-rows')")
            b.check(f"document.querySelectorAll('.book-rows textarea').length === {left - 1}")

    def edit_page():
        b.press("کارهای صفحه")
        b.press("ویرایش صفحه")
        b.check("document.querySelectorAll('.book-rows textarea').length === 4")

    close_editors()
    slow.append(SHORT)
    b.click("[data-pid]", 1)
    b.press("از اول", second)
    b.press("ترجمهٔ دوباره", "document.querySelector('[role=alertdialog]')")
    b.says("نیمهٔ اول", ".pair.running")
    b.press("توقف")
    b.says("متوقف شد", "[data-pid]:nth-of-type(2)")
    slow.clear()
    b.done()
    edit_page()
    assert b.js(labels) == ["ذخیرهٔ ویرایش", "انصراف"], ascii(b.js(labels))
    close_editors()
    assert b.js(labels) == ["ادامه", "از اول"], ascii(b.js(labels))
    edit_page()
    b.type_in(1, "ویرایش پس از توقف")
    b.press("ذخیرهٔ ویرایش", second)
    b.check(f"!{second}.querySelector('textarea') && {second}.innerText.includes('ویرایش پس از توقف')")
    close_editors()
    print("editing an interrupted paragraph OK", flush=True)

    # An error under a paragraph out of sight brings that paragraph into view, once.
    in_view = """(() => {const a = document.querySelector('.book-rows [role=alert]')?.getBoundingClientRect(),
        v = document.querySelector('.book-rows').getBoundingClientRect(); return !!a && a.top >= v.top - 1 && a.bottom <= v.bottom + 1})()"""
    scroll = "document.querySelector('.book-rows').scrollTop"
    b.size(1440, 560)
    b.mode("یک‌درمیان")
    down.append(1)
    for start, moves in ((9999, True), (12, False)):
        b.js(f"{scroll} = {start}")
        before = b.js(scroll)
        b.press("کارهای صفحه")
        b.press("روان‌سازی صفحه")
        b.says("ollama serve", "[data-pid]:nth-of-type(1) [role=alert]")
        b.check(in_view)
        time.sleep(.3)
        assert (b.js(scroll) != before) == moves, (before, b.js(scroll))
    b.js(f"{scroll} = 9999")  # The reader may scroll away again.
    time.sleep(.4)
    assert not b.js(in_view)
    down.clear()
    edit_page()
    b.type_in(0, "تیتر ویرایش‌شده")
    b.js(f"document.querySelectorAll('.book-rows textarea')[3].focus(); {scroll} = 9999")
    replies["/versions"] = 409
    b.press("ذخیرهٔ همه")
    b.says("test-failure", "[data-pid]:nth-of-type(1) [role=alert]")
    b.check(in_view)
    assert b.js("document.querySelector('.book-rows textarea').value") == "تیتر ویرایش‌شده"
    assert b.js("document.activeElement === document.querySelectorAll('.book-rows textarea')[3]")
    replies.clear()
    print("an error out of sight comes into view OK", flush=True)


# Contrast of every visible text in the reader against the nearest solid background.
CONTRAST = """(() => {
  const probe = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
  const rgb = c => { probe.clearRect(0, 0, 1, 1); probe.fillStyle = c; probe.fillRect(0, 0, 1, 1);
    return Array.from(probe.getImageData(0, 0, 1, 1).data); };
  const light = ([r, g, b]) => [r, g, b].map(v => v / 255).map(v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4)
    .reduce((sum, v, i) => sum + v * [.2126, .7152, .0722][i], 0);
  const bad = [];
  const walk = document.createTreeWalker(document.querySelector('.paragraph-reader'), NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const e = walk.currentNode.parentElement;
    if (!walk.currentNode.data.trim() || !e.checkVisibility() || e.closest('button:disabled, [aria-disabled=true]')) continue;
    let box = e, back;
    do { back = rgb(getComputedStyle(box).backgroundColor); box = box.parentElement; } while (box && back[3] < 250);
    const [a, b] = [light(rgb(getComputedStyle(e).color)), light(back)].sort((x, y) => y - x);
    const ratio = (a + .05) / (b + .05);
    if (ratio < 4.5) bad.push(walk.currentNode.data.trim().slice(0, 25) + ' ' + ratio.toFixed(2));
  }
  return bad;
})()"""

# Nothing sticks out sideways, and top row, book and bar follow each other.
LAYOUT = """(() => {
  const box = s => document.querySelector(s).getBoundingClientRect(), problems = [];
  if (document.documentElement.scrollWidth > innerWidth) problems.push('page wider than window');
  const reader = box('.paragraph-reader'), top = box('.reader-top'), shell = box('.book-shell'), dock = box('.dock');
  if (top.bottom > shell.top + 1) problems.push('book over the top row');
  for (const s of document.querySelectorAll('.sheet')) {
    const r = s.getBoundingClientRect();
    if (r.top < shell.top - 1 || r.bottom > shell.bottom + 1) problems.push('sheet leaves the book');
    if (r.height < 100) problems.push('sheet too low ' + r.height);
  }
  if (shell.bottom > dock.top + 1) problems.push('book over the bar');
  if (dock.bottom > innerHeight + 1) problems.push('bar below the window');
  for (const e of document.querySelectorAll('.reader-top *, .dock *, .sheet-head *, .sheet-folio *, .pair-tools, .cell')) {
    const r = e.getBoundingClientRect();
    if (r.width && (r.left < reader.left - 1 || r.right > reader.right + 1)) problems.push('outside: ' + (e.innerText || e.tagName).slice(0, 25));
  }
  const parts = Array.from(document.querySelectorAll('.dock button, .dock form, .dock .dock-text')).filter(e => e.checkVisibility());
  parts.forEach((a, i) => parts.slice(i + 1).forEach(c => {
    if (a.contains(c) || c.contains(a)) return;
    const p = a.getBoundingClientRect(), q = c.getBoundingClientRect();
    if (p.left < q.right - 1 && q.left < p.right - 1 && p.top < q.bottom - 1 && q.top < p.bottom - 1)
      problems.push('overlap: ' + (a.innerText || a.ariaLabel) + ' / ' + (c.innerText || c.ariaLabel));
  }));
  return problems;
})()"""


def narrow(ws, url, path):
    b = Browser(ws, url, path)

    def sound(name):
        for dark in (False, True):
            b.dark(dark)
            time.sleep(.1)
            assert b.js(LAYOUT) == [], (name, dark, ascii(b.js(LAYOUT)))
            assert b.js(CONTRAST) == [], (name, dark, ascii(b.js(CONTRAST)))
            b.shot(f"{name}-{'dark' if dark else 'light'}")
        b.dark(False)

    widths = (1440, 1000, 700, 390)
    for width in widths:
        b.size(width)
        sound(f"todo-{width}")

    # Pressing the mouse moves nothing, so the click always reaches the paragraph.
    b.size(700)
    b.click("[data-pid]", 1)
    b.says("۱ از ۵ بند", ".dock")
    b.check("!!Array.from(document.querySelectorAll('.dock .pair-tools')).find(t => t.checkVisibility())")
    spot = "(() => {const r = document.querySelector('[data-pid]').getBoundingClientRect(); return [r.x + r.width / 2, r.y + 8]})()"
    x, y = b.js(spot)
    b.send("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", clickCount=1)
    time.sleep(.15)
    assert b.js(spot) == [x, y], (y, b.js(spot))
    b.send("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", clickCount=1)
    b.says("تیتر آرام", "[data-pid]")
    b.says("۲ از ۵ بند", ".dock")
    b.click("[data-pid] .pair-state button")
    b.says("سلول", ".destination .pdf-table")
    b.says("۳ از ۵ بند", ".dock")
    b.size(1440)
    print("one real click translates in a narrow window OK", flush=True)

    # Both menus of the top row open inside the reader, also after the row wraps.
    outside = """(s => {const r = document.querySelector(s).getBoundingClientRect(),
        m = document.querySelector('main').getBoundingClientRect();
        return r.left >= m.left - 1 && r.right <= m.right + 1 && r.left >= 0 && r.right <= innerWidth ? '' : [r.left, r.right, m.left, m.right].join()})"""

    def menus_fit(width):
        b.size(width)
        for name, box in (("کارهای صفحه", ".reader-top [role=menu]"), ("تنظیمات متن", ".reader-top [role=dialog]")):
            b.press(name)
            b.check(f"!!document.querySelector('{box}')")
            assert b.js(f"{outside}('{box}')") == "", (width, box, b.js(f"{outside}('{box}')"))
            b.key("Escape")
            b.check(f"!document.querySelector('{box}')")

    for width in widths:
        menus_fit(width)
    b.size(1440)
    b.press("گفتگو با متن")
    for width in (1010, 1090):
        menus_fit(width)
    b.size(1440)
    b.press("بستن گفتگو")
    print("both menus open inside the reader OK", flush=True)
    slow.append("Every translator")
    b.press("ترجمهٔ صفحه")
    b.says("نیمهٔ اول", ".pair.running")
    for width in widths:
        b.size(width)
        sound(f"running-{width}")
    b.press("توقف")
    b.says("متوقف شد", ".book-rows")
    for width in widths:
        b.size(width)
        sound(f"stopped-{width}")
    slow.clear()
    down.append(1)
    b.press("ادامهٔ صفحه")
    b.says("ollama serve", ".book-rows [role=alert]")
    sound("failed-390")
    b.size(1440)
    sound("failed-1440")
    down.clear()
    b.press("ادامهٔ صفحه")
    b.done()
    print("running, stopped and failed at every width OK", flush=True)

    b.click("[data-pid]", 1)
    for width in widths:
        b.size(width)
        for name, code in (("کنار هم", "image"), ("متن", "text"), ("یک‌درمیان", "inter"), ("فقط ترجمه", "only")):
            if code == "inter":
                b.press("تصویر صفحه")
            b.press(name)
            time.sleep(.1)
            sound(f"{code}-{width}")
            assert b.strips() == 1, (width, code, b.strips())
            in_bar = b.js("!!Array.from(document.querySelectorAll('.pair-tools')).find(t => t.checkVisibility()).closest('.dock')")
            assert in_bar == (width <= 700), (width, code)
            if width > 700:
                wait(lambda: b.js(STRIP_CLEAR) == "clear" or print(ascii(b.js(STRIP_CLEAR))))
    print("four layouts, four widths, two themes OK", flush=True)

    b.size(700)
    dock = "document.querySelector('.dock .pair-tools')"
    b.press("روان‌تر کن", dock)
    b.says("روان: بند کوتاه.", ".pair.active")
    b.says("روان‌شده", ".dock .pair-tools")
    sound("refined-700")
    b.press("برگردان", dock)
    b.check("!document.querySelector('.pair.active').innerText.includes('روان: ')")
    b.press("کپی ترجمهٔ بند", dock)
    b.check("window.copied === 'بند کوتاه.'")
    b.press("ویرایش", dock)
    b.press("بستن", "document.querySelector('dialog')")
    b.press("از اول", dock)
    b.press("انصراف", "document.querySelector('[role=alertdialog]')")
    # The two pages lie above each other.
    b.press("کنار هم")
    b.check("""(() => {const [photo, text] = ['.photo', '.sheet:not(.photo)'].map(s => document.querySelector(s).getBoundingClientRect());
        return photo.bottom <= text.top + 1 && Math.abs(photo.width - text.width) < 2})()""")
    print("tools work from the bar at 700 OK", flush=True)

    # Every control in the reader shows where the keyboard is.
    for width in (1440, 390):
        b.size(width)
        b.js("document.querySelector('.reader-top button').focus()")
        seen = 0
        for _ in range(40):
            b.key("Tab")
            where = b.js("""(() => {const e = document.activeElement, s = getComputedStyle(e);
                if (!e.closest('.paragraph-reader')) return null;
                const ring = e.matches('.pdf-hit') ? getComputedStyle(e.querySelector('span')) : s;
                return [e.ariaLabel || e.innerText || e.tagName, ring.outlineStyle !== 'none' && parseFloat(ring.outlineWidth) >= 2]})()""")
            if where is None:
                break
            seen += 1
            assert where[1], (width, ascii(where[0]))
        assert seen >= 12, (width, seen)
    b.press("گفتگو با متن")
    b.check("!!document.querySelector('#chat-question')")
    print("visible focus and chat OK", flush=True)


PARTS = dict(bar=bar, menu=menu, sheet=sheet, spread=spread, states=states, narrow=narrow)

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    chosen = sys.argv[1:] or list(PARTS)
    if unknown := set(chosen) - set(PARTS):
        sys.exit("Unknown part: " + ", ".join(unknown))
    for name in chosen:
        for state in (asked, abandoned, refining, slow, down, replies):
            state.clear()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
            run(Path(temp), PARTS[name])
