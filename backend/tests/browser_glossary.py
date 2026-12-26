"""Run python backend/tests/browser_glossary.py after building frontend/dist.
Requires Chrome (or TEST_CHROME), like browser_memory. Fake model, synthetic PDF,
temporary storage. Add one part (manual, exits, scan, suggest, one, mismatch, finish) to run it alone; the
parts can run side by side. Set SHOTS to a folder to save screenshots.
"""
import asyncio
from contextlib import aclosing
import json
from pathlib import Path
import sys
import tempfile
import time

import httpx

import browser_book_page as page
import browser_memory
from browser_book_page import Browser, abandoned, asked, down, main, replies, run, slow, wait
from conftest import TEST_DOCS
from pdf_fixtures import make_pdf
from services import glossary as service, ollama_service
from services.model_queue import model_queue
from services.translation_repository import TranslationKey, Version

LINES = [
    ["Mirela Ashdown kept every first version in a locked drawer.", "We asked Mirela Ashdown about the working draft."],
    ["They walked to Harrow in the rain.", "Then Harrow closed its gates and Tobias Wren left."],
    ["A letter from Tobias Wren arrived.", "The TMG met on Tuesdays and the TMG voted."],
    ["Nobody in Harrow had read the letter.", "It said that Mirela Ashdown was gone."],
]
FOUND = {"Mirela Ashdown": 3, "Harrow": 3, "TMG": 2, "Tobias Wren": 2}
LEAVE = "document.querySelector('[role=alertdialog]')"
SHEET = "document.querySelector('.glossary')"
WARNS = """(() => {const e = new Event('beforeunload', {cancelable: true});
    window.dispatchEvent(e); return e.defaultPrevented})()"""

read = []  # pages the search has read
suggested = []  # [model, terms] of every batch that reached the model
examples = []  # the sentence of each term asked alone
held = []  # answers that are ready but not sent yet
unusable = []  # not empty: the model writes nothing usable


def noted_passages(paragraph, original=service.passages_of):
    read.append(paragraph.sources[0].page)
    return original(paragraph)


async def held_scan(*args, original=main.scan_book):
    """The real search. While "scan" is in `slow` it stays on page 2 and repeats its last event:
    a real search sends events all the time, and a silent stream may not reach the browser."""
    async with aclosing(original(*args)) as events:
        async for event in events:
            yield event
            while "scan" in slow and event.get("page", 0) >= 2:
                await asyncio.sleep(.05)
                yield event


async def suggest(items, language, model, background=True):
    """Like the real one: the request waits in the background queue and holds the only slot."""
    terms = [item["term"] for item in items.values()]
    async with model_queue.slot(background=background):
        suggested.append([model, terms])
        if not background:
            examples.append(items["t0"]["example"])
            if unusable:
                return {"t0": ""}
        if down:
            raise httpx.ConnectError("refused")
        try:
            while "suggest" in slow or "second" in slow and len(suggested) == 2:
                await asyncio.sleep(.05)
        except asyncio.CancelledError:
            abandoned.append([model, terms])
            raise
        return {key: "" if item["term"] == "TMG" else "معادل " + str(len(item["term"])) for key, item in items.items()}


async def held_suggest(*args, original=main.suggest_terms):
    """The real one. While "news" is in `slow`, a saved batch is not reported."""
    async with aclosing(original(*args)) as events:
        async for event in events:
            while "news" in slow and event.get("terms"):
                await asyncio.sleep(.05)
            yield event


class HeldAnswer:
    """Holds the finished answer of a request, so it arrives old: "list" for reading the terms,
    "added" for adding one. Not `@app.middleware("http")`, see FailTwice."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        name = {"GET": "list", "POST": "added"}.get(scope.get("method"))
        if name not in slow or not scope["path"].endswith("/terms"):
            return await self.app(scope, receive, send)
        answer = []

        async def keep(message):
            answer.append(message)

        await self.app(scope, receive, keep)
        held.append(name)
        while name in slow:
            await asyncio.sleep(.05)
        for message in answer:
            await send(message)


main.app.add_middleware(HeldAnswer)
browser_memory.delete_errors.clear()  # that test's own failures
service.passages_of = noted_passages
main.scan_book = held_scan
main.suggest_terms = held_suggest
service.PROGRESS_SECONDS = 0


class Glossary(Browser):
    """A tab with a small synthetic book, and what a reader does in its glossary."""

    def __init__(self, ws, url, path):
        self.send, self.js, self.check = page.browser_tools(ws)
        ollama_service.stream_translate = page.translate
        ollama_service.refine_translation = page.refine
        ollama_service.suggest_translations = suggest
        self.url = url
        self.path = make_pdf(path.parent, [[(40, 100 + 300 * i, line) for i, line in enumerate(lines)]
                                           for lines in LINES], "sample.pdf")
        self.open(2)

    def section(self, name):
        self.js(f"document.querySelector('nav button[title={name}]').click()")
        self.check(f"document.querySelector('nav [aria-current]').title === '{name}'")

    def glossary(self):
        self.section("واژه‌نامه")
        self.check(f"{SHEET}.checkVisibility() && !{SHEET}.innerText.includes('در حال دریافت')")

    def doc(self):
        return next(iter(main.documents.values()))

    def add_rows(self, names, state="candidate", target=""):
        """Rows as a search would leave them, without searching."""
        from db.models import Term
        doc = self.doc()
        with main.app.state.db.session(write=True) as session:
            for i, name in enumerate(names):
                session.add(Term(book_id=doc["book_id"], target_language="fa", source=name, key=service.term_key(name),
                                 target=target, state=state, origin="found", count=40 - i, first_page=1 + i,
                                 example=f"She wrote about {name} in the margin.", revision=1))

    def stored(self, language="fa"):
        return {t.source: t for t in self.doc()["glossary"].read(language)}

    def sources(self):
        return self.js("Array.from(document.querySelectorAll('.term .source')).map(e => e.innerText)")

    def lists(self, *names):
        self.check(f"JSON.stringify(Array.from(document.querySelectorAll('.term .source')).map(e => e.innerText))"
                   f" === {json.dumps(json.dumps(names, separators=(',', ':'), ensure_ascii=False), ensure_ascii=False)}")

    def holds(self, *names):
        """Every name once, in any order."""
        self.check(f"JSON.stringify(Array.from(document.querySelectorAll('.term .source')).map(e => e.innerText).sort())"
                   f" === {json.dumps(json.dumps(sorted(names), separators=(',', ':')))}")

    def tab(self, name, count=None):
        self.js(f"Array.from(document.querySelectorAll('.tabs button')).find(b => b.innerText.startsWith('{name}')).click()")
        self.check(f"document.querySelector('.tabs [aria-pressed=true]').innerText.startsWith('{name}')")
        if count is not None:
            self.tab_count(name, count)

    def tab_count(self, name, count):
        self.check(f"Array.from(document.querySelectorAll('.tabs button')).some(b => b.innerText === '{name} · {persian(count)}')")

    def row(self, name):
        return f"Array.from(document.querySelectorAll('.term')).find(r => r.querySelector('.source').innerText === '{name}')"

    def fill(self, element, text):
        self.check(f"!!({element})")
        self.js(f"""(() => {{const box = {element}; box.focus();
            Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(box, {json.dumps(text)});
            box.dispatchEvent(new Event('input', {{bubbles: true}}))}})()""")

    def write(self, name, text):
        self.fill(f"{self.row(name)}?.querySelector('input')", text)

    def value(self, name, text):
        self.check(f"{self.row(name)}?.querySelector('input').value === {json.dumps(text)}")

    def note(self, name, text):
        self.check(f"{self.row(name)}?.querySelector('.note').innerText === {json.dumps(text)}")

    def in_row(self, name, button):
        self.press(button, f"({self.row(name)})")

    def focus_in(self, name):
        self.check(f"document.activeElement === {self.row(name)}?.querySelector('input')")

    def form(self, source, target):
        self.press("افزودن اصطلاح")
        self.fill("document.querySelectorAll('.add input')[0]", source)
        self.fill("document.querySelectorAll('.add input')[1]", target)

    def language(self, code):
        self.js(f"""(() => {{const s = document.getElementById('target-lang'); s.value = '{code}';
            s.dispatchEvent(new Event('change', {{bubbles: true}}))}})()""")

    def model(self, name):
        self.js("document.querySelector('header [aria-haspopup=listbox]').click()")
        option = f"Array.from(document.querySelectorAll('[role=option]')).find(o => o.innerText.includes('{name}'))"
        self.check(f"!!({option})")
        self.js(f"({option}).click()")

    def choose(self, path):
        node = self.send("DOM.getDocument")["root"]["nodeId"]
        target = self.send("DOM.querySelector", nodeId=node, selector="input[type=file]")["nodeId"]
        self.send("DOM.setFileInputFiles", nodeId=target, files=[str(path)])

    def in_library(self):
        self.check("!!document.querySelector('.library-card') && !document.querySelector('.glossary')")
        wait(lambda: not main.documents)

    def from_library(self, name="sample.pdf"):
        self.check("!!document.querySelector('.library-card')")
        self.js(f"""Array.from(document.querySelectorAll('.library-card')).find(c => c.innerText.includes('{name}'))
            .querySelector('.library-open').click()""")
        self.check("!!document.querySelector('[data-pid]')")


def persian(number):
    return str(number).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


# Values of the approved artboard project/GlossaryPage.dc.html.
DESIGN = {
    "h1": {"fontSize": "22px", "fontWeight": "700"},
    ".glossary .title p": {"fontSize": "13.5px"},
    ".glossary .outlined": {"height": "44px", "fontSize": "13.5px", "borderRadius": "12px", "outlineStyle": "none",
                            "borderTopColor": "rgb(169, 160, 140)"},
    ".glossary .quiet": {"height": "44px", "fontSize": "13px"},
    ".tabs button": {"height": "36px", "fontSize": "13px"},
    ".glossary .search": {"height": "44px", "maxWidth": "300px", "borderRadius": "10px"},
    ".glossary .paper": {"borderRadius": "12px", "maxWidth": "1120px", "backgroundColor": "rgb(255, 253, 248)"},
    ".glossary .term": {"padding": "12px 22px"},
    ".glossary .source": {"fontSize": "17px", "fontWeight": "500"},
    ".glossary .meta": {"fontSize": "12.5px", "color": "rgb(94, 101, 115)"},
    ".glossary .example": {"fontSize": "13.5px", "textOverflow": "ellipsis"},
    ".glossary .answer .field": {"height": "44px", "width": "300px", "fontSize": "14.5px"},
    ".glossary .yes": {"height": "44px", "minWidth": "92px", "fontSize": "13.5px", "color": "rgb(46, 107, 94)"},
    ".glossary .no": {"height": "44px", "fontSize": "13.5px"},
    ".glossary-bar": {"borderRadius": "16px", "minHeight": "58px", "backgroundColor": "rgb(249, 247, 241)"},
    ".glossary-bar .primary": {"height": "44px", "borderRadius": "12px", "fontSize": "14px",
                               "backgroundColor": "rgb(46, 107, 94)"},
    ".glossary .tip": {"fontSize": "12.5px"},
}


def differences(b, design=None):
    return b.js(f"""Object.entries({json.dumps(design or DESIGN)}).flatMap(([where, wanted]) => {{
        const style = getComputedStyle(document.querySelector(where));
        return Object.entries(wanted).filter(([name, value]) => style[name] !== value)
            .map(([name, value]) => `${{where}} ${{name}}: ${{style[name]}} instead of ${{value}}`)}})""")


def manual(ws, url, path):
    b = Glossary(ws, url, path)
    b.glossary()
    b.says("هنوز اصطلاحی در این واژه‌نامه نیست", ".glossary")
    assert not b.js("document.querySelector('.paragraph-reader').checkVisibility()")
    b.shot("empty")
    # The same section from the document menu, which is all a narrow window has.
    b.js("document.querySelector('header [aria-haspopup=menu]').click()")
    b.press("خواندن", "document.querySelector('[role=menu]')")
    b.check("document.querySelector('.paragraph-reader').checkVisibility()")
    b.js("document.querySelector('header [aria-haspopup=menu]').click()")
    assert b.js("document.querySelector('[role=menuitem][aria-current]').innerText") == "خواندن"
    b.press("واژه‌نامهٔ این کتاب", "document.querySelector('[role=menu]')")
    b.check(f"{SHEET}.checkVisibility()")
    print("open from the navigation and the menu OK", flush=True)

    b.press("افزودن اصطلاح")
    b.check("document.activeElement === document.querySelector('.add input')")
    b.check("document.querySelector('.add .primary').disabled")
    b.form("  source   voice ", "صدای متن")
    b.key("Enter")
    b.check("!document.querySelector('.add')")
    b.lists("source voice")
    b.tab_count("تأییدشده", 1)
    b.note("source voice", "افزودهٔ شما")
    assert b.stored()["source voice"].state == "approved"
    b.form("Source Voice", "x")
    b.says("این اصطلاح از قبل در فهرست هست. نمایش آن", ".add")
    b.check("document.querySelector('.add .primary').disabled")
    b.shot("add")
    b.press("نمایش آن")
    b.check("document.querySelector('.search').value === 'source voice' && !document.querySelector('.add')")
    b.lists("source voice")
    # The other window added the same term a moment ago.
    b.fill("document.querySelector('.search')", "")
    b.doc()["glossary"].add("fa", "margin note", "یادداشت حاشیه")
    b.form("margin note", "دیگر")
    b.press("افزودن و تأیید")
    b.says("این اصطلاح از قبل در فهرست هست.", ".add")
    b.press("انصراف")
    b.lists("margin note", "source voice")
    # A term that cannot be saved keeps the typed text.
    replies["/terms"] = 503
    b.form("lamp", "چراغ")
    b.press("افزودن و تأیید")
    b.says("test-failure", ".add")
    b.check("document.querySelectorAll('.add input')[1].value === 'چراغ'")
    replies.clear()
    b.press("افزودن و تأیید")
    b.lists("lamp", "margin note", "source voice")
    # The old failure is gone with the form that had it.
    replies["/terms"] = 503
    b.form("window", "پنجره")
    b.press("افزودن و تأیید")
    b.says("test-failure", ".add")
    b.press("انصراف")
    b.press("افزودن اصطلاح")
    b.silent("test-failure", ".add")
    # Enter twice during a slow request adds the term once, without a false duplicate.
    replies["/terms"] = "gate"
    b.form("window", "پنجره")
    b.key("Enter")
    b.key("Enter")
    time.sleep(.2)
    replies.clear()
    b.lists("window", "lamp", "margin note", "source voice")
    time.sleep(.4)
    b.press("افزودن اصطلاح")
    b.silent("از قبل در فهرست", ".add")
    b.press("انصراف")
    b.in_row("window", "کنار گذاشتن")
    b.tab_count("ردشده", 1)
    b.tab("ردشده")
    b.in_row("window", "بازگرداندن")
    b.tab("برای تأیید", 1)
    with main.app.state.db.session(write=True) as session:
        from db.models import Term
        session.query(Term).filter_by(source="window").delete()
    b.section("خواندن")
    b.glossary()
    b.tab("تأییدشده", 3)
    print("adding, duplicates and failure OK", flush=True)

    # The next term is typed while the first one is still on its way.
    replies["/terms"] = "gate"
    b.form("first word", "اولی")
    b.key("Enter")
    b.fill("document.querySelectorAll('.add input')[0]", "second word")
    b.fill("document.querySelectorAll('.add input')[1]", "دومی")
    replies.clear()
    b.holds("first word", "lamp", "margin note", "source voice")
    time.sleep(.4)
    b.check("document.querySelectorAll('.add input')[0]?.value === 'second word'")
    b.check("document.querySelectorAll('.add input')[1].value === 'دومی'")
    assert not b.js("document.querySelector('.add [role=alert]')?.innerText")
    b.press("افزودن و تأیید")
    b.check("!document.querySelector('.add')")
    b.holds("second word", "first word", "lamp", "margin note", "source voice")
    # The list was read before the term was added, and arrives after it.
    held.clear()
    slow[:] = ["list"]
    b.section("خواندن")
    b.glossary()
    wait(lambda: held == ["list"])
    b.form("third word", "سومی")
    b.key("Enter")
    b.check("!document.querySelector('.add')")
    b.tab_count("تأییدشده", 6)
    slow.clear()
    time.sleep(.5)
    b.holds("third word", "second word", "first word", "lamp", "margin note", "source voice")
    # The other way round: the list already holds the term when the answer of adding it arrives.
    held.clear()
    slow[:] = ["added"]
    b.form("fourth word", "چهارمی")
    b.key("Enter")
    wait(lambda: held == ["added"])
    b.section("خواندن")
    b.glossary()
    b.tab_count("تأییدشده", 7)
    slow.clear()
    b.check("!document.querySelector('.add')")
    b.holds("fourth word", "third word", "second word", "first word", "lamp", "margin note", "source voice")
    with main.app.state.db.session(write=True) as session:
        session.query(Term).filter(Term.source.endswith(" word")).delete()
    b.section("خواندن")
    b.glossary()
    b.holds("lamp", "margin note", "source voice")
    print("typing on and late answers OK", flush=True)

    names = ["Mirela Ashdown", "Tobias Wren", "working draft", "Harrow Institute", "quiet hours"]
    b.add_rows(names)
    b.section("خواندن")
    b.glossary()  # a visit reads the list again
    b.tab("برای تأیید", 5)
    b.lists(*names)
    b.says("۵ اصطلاح منتظر تأیید شما", ".glossary-bar")
    b.says("۴۰ بار · از صفحهٔ ۱", ".term")
    b.js("document.activeElement.blur()")
    assert differences(b) == [], differences(b)
    b.shot("list")
    for width in (700, 390):
        b.size(width)
        outside = b.js("""Array.from(document.querySelectorAll('.glossary *')).filter(e => {
            const r = e.getBoundingClientRect(); return r.width && (r.left < -1 || r.right > innerWidth + 1)}).length""")
        assert outside == 0 and b.js("document.documentElement.scrollWidth <= innerWidth"), (width, outside)
        b.shot(f"list-{width}")
    b.size(1440, 960)
    b.check(f"{b.row('Mirela Ashdown')}.querySelector('.yes').disabled")
    b.write("Mirela Ashdown", "میرلا اشداون")
    b.key("Enter")
    b.focus_in("Tobias Wren")
    b.lists(*names[1:])
    b.key("Enter")  # empty: nothing happens
    b.write("Tobias Wren", "توبیاس رن")
    b.in_row("Tobias Wren", "تأیید")
    b.focus_in("working draft")
    b.in_row("Harrow Institute", "رد")
    b.lists("working draft", "quiet hours")
    b.tab("ردشده", 1)
    assert b.js("document.querySelector('.term input').readOnly")
    b.in_row("Harrow Institute", "بازگرداندن")
    b.says("اصطلاح ردشده‌ای نیست", ".glossary")
    b.tab("برای تأیید", 3)
    b.tab("تأییدشده", 5)
    b.write("Tobias Wren", "توبیاس رِن")
    b.note("Tobias Wren", "ذخیره نشده")
    b.in_row("Tobias Wren", "برگرداندن")
    b.value("Tobias Wren", "توبیاس رن")
    b.write("Tobias Wren", "")
    b.check(f"{b.row('Tobias Wren')}.querySelector('.yes').disabled")
    b.write("Tobias Wren", "توبیاس رِن")
    b.key("Enter")
    b.note("Tobias Wren", "")
    b.focus_in("Tobias Wren")
    b.in_row("lamp", "کنار گذاشتن")
    b.tab_count("ردشده", 1)
    # Search in the term and in the translation. An Arabic keyboard writes another ی and ک.
    b.fill("document.querySelector('.search')", "WREN")
    b.lists("Tobias Wren")
    b.fill("document.querySelector('.search')", "توبياس")
    b.lists("Tobias Wren")
    b.fill("document.querySelector('.search')", "نیست")
    b.says("چیزی پیدا نشد", ".glossary")
    b.open(2)  # reload the page
    b.glossary()
    b.tab("برای تأیید", 3)
    b.lists("working draft", "Harrow Institute", "quiet hours")
    b.tab("تأییدشده", 4)
    b.value("Tobias Wren", "توبیاس رِن")
    b.value("Mirela Ashdown", "میرلا اشداون")
    b.tab("ردشده", 1)
    b.lists("lamp")
    print("approve, edit, reject, restore and search survive a reload OK", flush=True)

    # Another window changed the term first.
    b.tab("تأییدشده")
    term = b.stored()["Tobias Wren"]
    b.doc()["glossary"].change(term.id, "save", term.revision, "رن")
    b.write("Tobias Wren", "توبیاس")
    b.in_row("Tobias Wren", "ذخیره")
    b.says("این اصطلاح در پنجرهٔ دیگری تغییر کرده است.", ".glossary")
    b.value("Tobias Wren", "توبیاس")
    assert b.stored()["Tobias Wren"].target == "رن"
    b.in_row("Tobias Wren", "برگرداندن")
    b.value("Tobias Wren", "رن")
    print("a change in another window is not overwritten OK", flush=True)

    # Reading goes on behind the glossary.
    b.section("خواندن")
    asked.clear()
    slow[:] = [LINES[0][0]]
    b.press("ترجمهٔ صفحه")
    wait(lambda: asked)
    b.glossary()
    b.js("document.activeElement.blur()")
    for key, code in (("t", "KeyT"), ("ArrowLeft", "ArrowLeft"), ("Escape", "Escape")):
        b.key(key, code)
    time.sleep(.3)
    assert len(asked) == 1 and not abandoned
    slow.clear()
    wait(lambda: len(asked) == 2)
    b.section("خواندن")
    b.done()
    b.check("document.getElementById('page-number').value === '۱'")
    b.js("document.querySelector(\"button[aria-label='کارهای صفحه']\").click()")
    b.press("ویرایش صفحه")
    b.type_in(0, "ویرایش باز")
    b.glossary()
    b.section("خواندن")
    b.check("document.querySelector('.book-rows textarea').value === 'ویرایش باز'")
    # The page image kept its size while it was hidden.
    b.check("document.querySelector('.photo img').getBoundingClientRect().width > 200")
    print("translation and open edits survive the glossary OK", flush=True)


def exits(ws, url, path):
    """Every way out with an unsaved edit, a failed request and a slow request."""
    b = Glossary(ws, url, path)
    b.add_rows(["Tobias Wren", "quiet hours"])
    b.add_rows(["Harrow"], "approved", "هرو")
    ids = {name: term.id for name, term in b.stored().items()}

    def edit(name="Tobias Wren", text="توبیاس"):
        b.glossary()
        b.tab("تأییدشده" if name == "Harrow" else "برای تأیید")
        b.write(name, text)

    def by_button():
        b.js("document.querySelector('#return-library').click()")

    def by_navigation():
        b.js("document.querySelector('nav button[title=کتابخانه]').click()")

    number = 0
    for leave in (by_button, by_navigation):
        number += 1
        edit(text=f"نخست {number}")
        assert b.js(WARNS)
        leave()
        b.press("انصراف", LEAVE)
        b.value("Tobias Wren", f"نخست {number}")
        replies[f"/terms/{ids['Tobias Wren']}"] = 503
        leave()
        b.press("ذخیره و بازگشت", LEAVE)
        b.says("test-failure", "[role=alertdialog]")
        b.press("انصراف", LEAVE)
        b.value("Tobias Wren", f"نخست {number}")
        replies[f"/terms/{ids['Tobias Wren']}"] = "gate"
        leave()
        b.press("ذخیره و بازگشت", LEAVE)
        time.sleep(.3)
        assert b.js(f"{LEAVE}.getAttribute('aria-busy')") == "true"
        assert b.js(f"{LEAVE}.querySelectorAll('button:enabled').length") == 0
        replies.clear()
        b.in_library()
        b.from_library()
        term = b.stored()["Tobias Wren"]
        assert (term.target, term.state) == (f"نخست {number}", "candidate")  # saved, not approved
        edit(text="دورریختنی")
        leave()
        b.press("بازگشت بدون ذخیره", LEAVE)
        b.in_library()
        b.from_library()
        assert b.stored()["Tobias Wren"].target == f"نخست {number}"
    print("library button and side navigation OK", flush=True)

    edit(text="برای سند تازه")
    b.choose(TEST_DOCS / "sample.docx")
    b.press("انصراف", LEAVE)
    replies[f"/terms/{ids['Tobias Wren']}"] = 503
    b.choose(TEST_DOCS / "sample.docx")
    b.press("ذخیره و باز کردن", LEAVE)
    b.says("test-failure", "[role=alertdialog]")
    replies.clear()
    b.press("ذخیره و باز کردن", LEAVE)
    b.check("document.querySelector('header [aria-haspopup=menu]')?.innerText.includes('sample.docx')")
    b.check("document.querySelector('nav [aria-current]').title === 'خواندن'")
    b.glossary()
    b.says("هنوز اصطلاحی در این واژه‌نامه نیست", ".glossary")  # another book, another list
    by_button()
    b.in_library()
    b.from_library()
    assert b.stored()["Tobias Wren"].target == "برای سند تازه"
    print("a new document OK", flush=True)

    # A change that is still on its way counts as unsaved, and a failure is not lost.
    b.glossary()
    b.tab("برای تأیید")
    replies[f"/terms/{ids['Tobias Wren']}"] = "gate"
    b.in_row("Tobias Wren", "تأیید")
    assert b.js(WARNS)
    by_button()
    b.press("ذخیره و بازگشت", LEAVE)
    replies.clear()
    b.in_library()
    b.from_library()
    assert b.stored()["Tobias Wren"].state == "approved"
    b.glossary()
    b.tab("تأییدشده")
    replies[f"/terms/{ids['Tobias Wren']}"] = 503
    b.in_row("Tobias Wren", "کنار گذاشتن")
    b.note("Tobias Wren", "test-failure")
    replies.clear()
    assert not b.js(WARNS)
    print("slow and failed changes OK", flush=True)

    # The other window changed the term after the text was typed. A visit to the reading page
    # reads the list again, and the change is still not overwritten without a word.
    edit("Harrow", "نوشتهٔ من")
    term = b.stored()["Harrow"]
    b.doc()["glossary"].change(term.id, "save", term.revision, "نوشتهٔ دیگر")
    b.section("خواندن")
    b.glossary()
    time.sleep(.3)
    b.value("Harrow", "نوشتهٔ من")
    b.in_row("Harrow", "ذخیره")
    b.note("Harrow", "این اصطلاح در پنجرهٔ دیگری تغییر کرده است.")
    b.value("Harrow", "نوشتهٔ من")
    assert b.stored()["Harrow"].target == "نوشتهٔ دیگر"
    by_button()  # now the reader knows, and may decide to keep the own text
    b.press("ذخیره و بازگشت", LEAVE)
    b.in_library()
    b.from_library()
    assert b.stored()["Harrow"].target == "نوشتهٔ من"
    # The same on the way out, before the reader has seen the message.
    edit("Harrow", "بار دوم")
    term = b.stored()["Harrow"]
    b.doc()["glossary"].change(term.id, "save", term.revision, "دیگر")
    b.section("خواندن")
    b.glossary()
    time.sleep(.3)
    by_button()
    b.press("ذخیره و بازگشت", LEAVE)
    b.says("در پنجرهٔ دیگری تغییر کرده است", "[role=alertdialog]")
    b.press("انصراف", LEAVE)
    b.in_row("Harrow", "برگرداندن")
    b.value("Harrow", "دیگر")
    # Saving twice in a row is no conflict with oneself.
    b.write("Harrow", "یک")
    b.key("Enter")
    b.write("Harrow", "دو")
    wait(lambda: b.stored()["Harrow"].target == "یک")
    b.check(f"{b.row('Harrow')}.ariaBusy === 'false'")
    b.key("Enter")
    b.note("Harrow", "")
    wait(lambda: b.stored()["Harrow"].target == "دو")
    print("a change in another window is never overwritten unseen OK", flush=True)

    # The language is not an exit: the text waits, and it is saved in its own language.
    edit("Harrow", "بنیاد هرو")
    b.form("Lantern", "فانوس")
    b.language("de")
    b.check("document.querySelectorAll('.add input')[1].value === ''")
    assert b.js(WARNS)
    b.fill("document.querySelectorAll('.add input')[0]", "Accord")
    b.fill("document.querySelectorAll('.add input')[1]", "Abkommen")
    b.language("fa")
    b.check("document.querySelectorAll('.add input')[1]?.value === 'فانوس'")
    b.value("Harrow", "بنیاد هرو")
    b.language("de")
    by_button()
    b.press("ذخیره و بازگشت", LEAVE)
    b.in_library()
    b.language("fa")
    b.from_library()
    assert b.stored()["Harrow"].target == "بنیاد هرو" and b.stored()["Lantern"].target == "فانوس"
    assert [t.target for t in b.stored("de").values()] == ["Abkommen"]
    # Half a form cannot be saved, and the reader is told so.
    b.glossary()
    b.form("half", "")
    by_button()
    b.press("ذخیره و بازگشت", LEAVE)
    b.says("فرم افزودن اصطلاح کامل نیست.", "[role=alertdialog]")
    b.press("انصراف", LEAVE)
    b.press("انصراف", "document.querySelector('.add')")
    assert not b.js(WARNS)
    print("language change and the form OK", flush=True)

    # Both sections have unsaved text.
    b.section("خواندن")
    b.press("ترجمهٔ صفحه")
    b.done()
    b.js("document.querySelector(\"button[aria-label='کارهای صفحه']\").click()")
    b.press("ویرایش صفحه")
    b.type_in(0, "ویرایش بند")
    edit("Harrow", "هرو تازه")
    by_button()
    b.press("ذخیره و بازگشت", LEAVE)
    b.in_library()
    b.from_library()
    b.says("ویرایش بند", ".book-rows")
    assert b.stored()["Harrow"].target == "هرو تازه"
    # Deleting: cancelled, failed, then done.
    edit("Harrow", "نیمه‌کاره")
    menu = "document.querySelector('header [aria-haspopup=menu]').click()"
    b.js(menu)
    b.press("حذف این سند…")
    b.press("انصراف", LEAVE)
    b.value("Harrow", "نیمه‌کاره")
    replies[b.doc()["copy_id"]] = 409
    b.js(menu)
    b.press("حذف این سند…")
    b.press("حذف کن", LEAVE)
    b.says("test-failure", "[role=alertdialog]")
    b.press("انصراف", LEAVE)
    b.value("Harrow", "نیمه‌کاره")
    replies.clear()
    b.js(menu)
    b.press("حذف این سند…")
    b.press("حذف کن", LEAVE)
    b.check("document.querySelectorAll('.library-card').length === 1")
    with main.app.state.db.session() as session:
        from sqlalchemy import text
        assert session.scalar(text("select count(*) from terms")) == 0
    print("both sections and deletion OK", flush=True)


def scan(ws, url, path):
    b = Glossary(ws, url, path)
    b.glossary()
    b.says("پیدا کردن اصطلاح‌ها", ".glossary-bar .primary")
    b.says("بدون مدل و بدون اینترنت", ".glossary-bar")
    slow.append("scan")
    b.press("پیدا کردن اصطلاح‌ها")
    b.says("در حال خواندن متن کتاب", ".glossary")
    b.says("صفحهٔ ۲ از ۴", ".glossary-bar")
    b.check("document.querySelector('.track span').style.width === '50%'")
    b.shot("scan")
    b.press("توقف")
    b.says("بررسی متوقف شد", ".glossary")
    b.shot("stopped")
    slow.clear()
    time.sleep(.4)
    assert b.stored() == {} and max(read) == 2

    # Reading meanwhile does not stop the search.
    slow.append("scan")
    b.press("بررسی دوباره")
    b.says("صفحهٔ ۲ از ۴", ".glossary-bar")
    b.section("خواندن")
    b.press("ترجمهٔ صفحه")
    b.done()
    b.glossary()
    b.says("صفحهٔ ۲ از ۴", ".glossary-bar")
    slow.clear()
    b.tab_count("برای تأیید", 4)
    b.lists("Mirela Ashdown", "Harrow", "Tobias Wren", "TMG")
    assert {name: term.count for name, term in b.stored().items()} == FOUND
    b.says("۳ بار · از صفحهٔ ۲", ".term:nth-child(2)")
    b.says("۴ اصطلاح منتظر تأیید شما", ".glossary-bar")
    print("empty, search, stop and reading meanwhile OK", flush=True)

    # Search again: the list stays usable, decisions and typed text stay.
    b.in_row("TMG", "رد")
    b.write("Harrow", "هرو")
    slow.append("scan")
    b.press("بررسی دوبارهٔ کتاب")
    b.says("صفحهٔ ۲ از ۴", ".glossary-bar")
    b.write("Tobias Wren", "توبیاس")
    b.key("Enter")
    b.lists("Mirela Ashdown", "Harrow")
    slow.clear()
    b.says("۲ اصطلاح منتظر تأیید شما", ".glossary-bar")
    b.value("Harrow", "هرو")
    b.tab_count("ردشده", 1)
    b.tab_count("تأییدشده", 1)
    slow.append("scan")
    b.press("بررسی دوبارهٔ کتاب")
    b.says("صفحهٔ ۲ از ۴", ".glossary-bar")
    b.press("توقف")
    b.says("بررسی متوقف شد. فهرست تغییر نکرد.", ".glossary-bar")
    b.lists("Mirela Ashdown", "Harrow")
    slow.clear()
    # The request fails: a clear message, and the old list.
    replies["/terms/scan"] = 503
    b.press("بررسی دوبارهٔ کتاب")
    b.says("بررسی کتاب کامل نشد. test-failure فهرست قبلی حفظ شد.", ".glossary-alert")
    b.lists("Mirela Ashdown", "Harrow")
    replies.clear()
    print("search again, stop and failure keep the list OK", flush=True)

    # A search deletes a candidate it no longer finds. Text typed for it stays in sight and is saved.
    glossary = b.doc()["glossary"]
    b.write("Harrow", "")
    b.add_rows(["Ghost One", "Ghost Two", "Ghost Three", "Ghost Four", "Ghost Five"])
    b.section("خواندن")
    b.glossary()
    for name in ("One", "Two", "Three", "Four"):
        b.write("Ghost " + name, "روح " + name)
    b.press("بررسی دوبارهٔ کتاب")
    b.check(f"!{b.row('Ghost Five')}")
    b.says("پیشنهاد معادل برای", ".glossary-bar .primary")
    assert not [name for name in b.stored() if name.startswith("Ghost")]
    for name in ("One", "Two", "Three", "Four"):
        b.value("Ghost " + name, "روح " + name)
    assert b.js(WARNS)
    b.in_row("Ghost One", "تأیید")
    b.in_row("Ghost Two", "رد")
    wait(lambda: {"Ghost One", "Ghost Two"} <= set(b.stored()))
    # Found again under a new number: the text moves to the new row.
    b.add_rows(["Ghost Three"])
    b.section("خواندن")
    b.glossary()
    b.check("Array.from(document.querySelectorAll('.term .source')).filter(e => e.innerText === 'Ghost Three').length === 1")
    b.value("Ghost Three", "روح Three")
    # Another window deletes one that this window has not read again.
    b.add_rows(["Ghost Six"])
    b.section("خواندن")
    b.glossary()
    b.write("Ghost Six", "روح Six")
    glossary.save_scan("fa", [])
    b.js("document.querySelector('#return-library').click()")
    b.press("ذخیره و بازگشت", LEAVE)
    b.in_library()
    b.from_library()
    ghosts = {name: (t.state, t.target) for name, t in b.stored().items() if name.startswith("Ghost")}
    assert ghosts == {"Ghost One": ("approved", "روح One"), "Ghost Two": ("rejected", ""),
                      **{"Ghost " + n: ("candidate", "روح " + n) for n in ("Three", "Four", "Six")}}, ghosts
    with main.app.state.db.session(write=True) as session:
        from db.models import Term
        session.query(Term).filter(Term.source.startswith("Ghost")).delete()
    b.glossary()
    b.press("بررسی دوبارهٔ کتاب")
    b.lists("Mirela Ashdown", "Harrow")
    print("text of a deleted candidate is kept and saved OK", flush=True)

    # Only part of a long list fits.
    b.write("Harrow", "")
    from db import glossary as store
    store.LIST_LIMIT, limit = 1, store.LIST_LIMIT
    b.press("بررسی دوبارهٔ کتاب")
    b.says("۱ از ۲ مورد پرتکرار در فهرست آمد", ".glossary-bar")
    b.lists("Mirela Ashdown")
    store.LIST_LIMIT = limit
    # Leaving the book ends the search.
    slow.append("scan")
    b.press("بررسی دوبارهٔ کتاب")
    b.says("صفحهٔ ۲ از ۴", ".glossary-bar")
    before = b.stored()
    storage = b.doc()["glossary"]
    read.clear()
    b.js("document.querySelector('#return-library').click()")
    b.in_library()
    slow.clear()
    time.sleep(.4)
    assert {t.source: t for t in storage.read("fa")} == before and not [n for n in read if n > 2]
    # So does another language, and coming back does not start it again.
    b.from_library()
    b.glossary()
    slow.append("scan")
    b.press("بررسی دوبارهٔ کتاب")
    b.says("صفحهٔ ۲ از ۴", ".glossary-bar")
    b.language("de")
    b.says("هنوز اصطلاحی در این واژه‌نامه نیست", ".glossary")
    b.language("fa")
    b.says("۱ اصطلاح منتظر تأیید شما", ".glossary-bar")
    slow.clear()
    print("list limit, leaving the book and another language OK", flush=True)

    b.write("Mirela Ashdown", "هرو")
    b.key("Enter")
    b.says("همهٔ اصطلاح‌ها بررسی شدند", ".glossary-bar")
    b.says("چیزی برای تأیید نمانده است", ".glossary")
    b.check("!document.querySelector('.glossary-bar .primary')")
    b.shot("done")
    # A book without repeated names.
    b.choose(TEST_DOCS / "sample.docx")
    b.check("document.querySelector('header [aria-haspopup=menu]')?.innerText.includes('sample.docx')")
    b.glossary()
    found, service.find_candidates = service.find_candidates, lambda *args: []
    b.press("پیدا کردن اصطلاح‌ها")
    b.says("اصطلاح پرتکراری پیدا نشد", ".glossary")
    b.says("بررسی دوباره", ".glossary-bar .primary")
    b.shot("none")
    service.find_candidates = found
    print("all done and nothing found OK", flush=True)


def suggestions(ws, url, path):
    async def models(**kw):
        return ["qwen3:4b-instruct", "other:4b"]

    ollama_service.list_models = models
    b = Glossary(ws, url, path)
    names = [f"Name {letter}" for letter in "ABCDEFGHIJ"]
    b.add_rows([*names[:8], "TMG", names[8]])
    b.glossary()
    b.tab_count("برای تأیید", 10)
    b.write("Name B", "نوشتهٔ من")
    b.says("پیشنهاد معادل برای ۹ اصطلاح", ".glossary-bar .primary")
    slow[:] = ["suggest"]
    b.press("پیشنهاد معادل برای ۹ اصطلاح")
    wait(lambda: suggested)
    b.says("در حال پیشنهاد معادل · ۰ از ۱۰", ".glossary-bar")
    b.note("Name A", "در نوبت پیشنهاد")
    # The user goes on writing and approving meanwhile. Reading and translating too.
    b.write("Name C", "سه")
    b.key("Enter")
    b.tab_count("تأییدشده", 1)
    b.section("خواندن")
    b.press("ترجمهٔ صفحه")
    b.done()
    b.glossary()
    b.write("Name D", "در حال نوشتن")
    slow[:] = ["second"]
    b.says("در حال پیشنهاد معادل · ۸ از ۱۰", ".glossary-bar")
    b.note("Name A", "پیشنهاد مدل")
    b.note("Name I", "در نوبت پیشنهاد")
    b.shot("suggest")
    b.dark(True)
    b.shot("suggest-dark")
    b.dark(False)
    slow.clear()
    b.says("پیشنهاد معادل برای ۱ اصطلاح", ".glossary-bar .primary")
    b.value("Name A", "معادل 6")
    b.note("Name A", "پیشنهاد مدل")
    b.value("Name B", "نوشتهٔ من")
    b.value("Name D", "در حال نوشتن")
    b.note("TMG", "پیشنهادی نیامد؛ خودتان بنویسید")
    assert [len(terms) for _, terms in suggested] == [8, 2]
    assert b.stored()["Name C"].target == "سه"
    # The suggestion changed the revision of this row, and approving the typed text still works.
    b.write("Name D", "چهار")
    b.key("Enter")
    b.tab_count("تأییدشده", 2)
    assert b.stored()["Name D"].target == "چهار"
    b.write("Name A", "ویرایش")
    b.note("Name A", "")
    b.write("Name A", "معادل 6")
    b.note("Name A", "پیشنهاد مدل")
    print("suggestions never replace the user's text OK", flush=True)

    # The user approves an empty row at the moment its suggestion is saved.
    b.write("TMG", "گروه")
    term = b.stored()["TMG"]
    b.doc()["glossary"].save_suggestions([(term.id, term.revision, "دیر رسید")])
    b.in_row("TMG", "تأیید")
    b.tab_count("تأییدشده", 3)
    assert b.stored()["TMG"].target == "گروه"

    # Ollama fails in the second batch: the first one stays, and only the rest is sent again.
    b.add_rows([f"More {letter}" for letter in "ABCDEFGHIJ"])
    b.section("خواندن")
    b.glossary()
    suggested.clear()
    original = ollama_service.suggest_translations

    async def fails_later(items, language, model):
        if suggested:
            down.append(1)
        return await original(items, language, model)

    ollama_service.suggest_translations = fails_later
    b.press("پیشنهاد معادل برای ۱۰ اصطلاح")
    b.says("پیشنهاد معادل کامل نشد. ارتباط با Ollama برقرار نشد. در ترمینال ollama serve را اجرا کنید."
           " معادل‌هایی که تا اینجا آمده‌اند ذخیره شده‌اند.", ".glossary-alert")
    b.says("تلاش دوباره", ".glossary-bar .primary")
    b.shot("error")
    b.dark(True)
    b.shot("error-dark")
    b.dark(False)
    b.value("More A", "معادل 6")
    down.clear()
    suggested.clear()
    ollama_service.suggest_translations = original
    b.press("تلاش دوباره")
    b.check("!document.querySelector('.glossary-alert') && !document.querySelector('.glossary-bar .primary')")
    assert [len(terms) for _, terms in suggested] == [2]
    print("failure keeps the finished ones and tries the rest OK", flush=True)

    # The batch is saved, but the news of it never arrives: the list is read again.
    for change in (lambda: b.press("توقف"), lambda: b.model("other:4b")):
        names = [f"News {letter}{len(b.stored())}" for letter in "AB"]
        b.add_rows(names)
        b.section("خواندن")
        b.glossary()
        slow[:] = ["news"]
        b.write(names[1], "نوشتهٔ من")
        b.press("پیشنهاد معادل برای ۲ اصطلاح" if b.js("document.querySelector('.glossary-bar .primary').innerText.includes('۲')")
                else "پیشنهاد معادل برای ۱ اصطلاح")
        wait(lambda: b.stored()[names[0]].target)
        time.sleep(.2)
        b.value(names[0], "")
        change()
        b.value(names[0], f"معادل {len(names[0])}")
        b.value(names[1], "نوشتهٔ من")
        slow.clear()
        b.says("تأیید", ".glossary")
        b.check("!document.querySelector('.glossary-bar .count')")
    b.model("qwen3:4b-instruct")
    print("saved suggestions are always shown OK", flush=True)

    # Changing the mind: stop, another model, back to the first one, leaving the book.
    def start():
        b.add_rows([f"Next {letter}{len(suggested)}" for letter in "ABC"])
        b.section("خواندن")
        b.glossary()
        abandoned.clear()
        suggested.clear()

    def running(model, times):
        wait(lambda: len(suggested) == times and suggested[-1][0] == model)

    def free():
        wait(lambda: not model_queue._busy and not model_queue._background)

    start()
    slow[:] = ["suggest"]
    b.press("پیشنهاد معادل برای ۳ اصطلاح")
    running("qwen3:4b-instruct", 1)
    b.press("توقف")
    free()
    assert len(abandoned) == 1
    b.press("پیشنهاد معادل برای ۳ اصطلاح")
    running("qwen3:4b-instruct", 2)
    b.model("other:4b")
    running("other:4b", 3)
    assert len(abandoned) == 2
    b.model("qwen3:4b-instruct")
    running("qwen3:4b-instruct", 4)
    assert [model for model, _ in abandoned] == ["qwen3:4b-instruct", "qwen3:4b-instruct", "other:4b"]
    b.section("خواندن")  # goes on behind the reading page
    time.sleep(.2)
    assert len(abandoned) == 3
    b.js("document.querySelector('#return-library').click()")
    b.press("ذخیره و بازگشت", LEAVE)  # the text typed at the start
    b.in_library()
    free()
    assert len(abandoned) == 4
    # While a request waits in the queue, leaving takes it out of the queue.
    b.from_library()
    b.glossary()
    b.check("document.querySelector('.glossary-bar .primary').innerText.includes('پیشنهاد معادل')")
    abandoned.clear()
    suggested.clear()

    async def hold():
        async with model_queue.slot():
            while "hold" in slow:
                await asyncio.sleep(.02)

    slow[:] = ["hold"]
    wait(lambda: running_loop)
    work = asyncio.run_coroutine_threadsafe(hold(), running_loop[0])
    b.press("پیشنهاد معادل برای ۳ اصطلاح")
    wait(lambda: model_queue._background)
    b.js("document.querySelector('#return-library').click()")
    b.in_library()
    slow.clear()
    work.result(3)
    free()
    assert not suggested
    print("stop, other models and leaving free the model OK", flush=True)


# Values of the approved artboard project/GlossarySuggestOne.dc.html.
ONE_DESIGN = {
    ".add .asked": {"rowGap": "6px"},
    ".add .asked > div": {"columnGap": "8px"},
    ".add .asked .outlined": {"height": "44px", "minWidth": "132px", "fontSize": "13.5px", "fontWeight": "600",
                              "borderRadius": "12px", "borderTopColor": "rgb(169, 160, 140)",
                              "backgroundColor": "rgb(255, 253, 248)"},
    ".add .asked .outlined svg": {"color": "rgb(46, 107, 94)"},
    ".add .add-note": {"fontSize": "13px", "minHeight": "21px", "color": "rgb(74, 82, 96)"},
}


def one(ws, url, path):
    """The model suggests a translation for the one term in the form."""
    async def models(**kw):
        return ["qwen3:4b-instruct", "other:4b"]

    async def chat(*args):
        return "Mock reply."

    ollama_service.list_models = models
    ollama_service.chat_with_context = chat
    first, other = "qwen3:4b-instruct", "other:4b"
    ASK, FOUND_TEXT = "پیشنهاد معادل", "پیشنهاد مدل است."
    b = Glossary(ws, url, path)
    button = "document.querySelector('.asked button')"
    target = "document.querySelectorAll('.add input')[1]"

    def asks(label, enabled=True):
        b.check(f"{button}?.innerText.trim() === '{label}' && {button}.disabled === {str(not enabled).lower()}")

    def holds(text):
        b.check(f"{target}?.value === {json.dumps(text)}")

    def running(model, times):
        wait(lambda: len(suggested) == times and suggested[-1][0] == model)

    def free():
        wait(lambda: not model_queue._busy and not model_queue._background and not model_queue._foreground)

    def fresh():
        for state in (suggested, abandoned, examples):
            state.clear()

    # A word of the page, its suggestion, a change by the user, and only then the glossary.
    b.press("متن")
    b.check("!!document.querySelector('.origin .reading-src')")
    b.js("""(() => {const e = document.querySelector('.origin .reading-src'), range = document.createRange();
        range.setStart(e.firstChild, 0); range.setEnd(e.firstChild, 14);
        getSelection().removeAllRanges(); getSelection().addRange(range);
        e.dispatchEvent(new MouseEvent('mouseup', {bubbles: true}))})()""")
    b.press("به واژه‌نامه", "document.querySelector('.quick-look')")
    asks(ASK)
    b.js("document.activeElement.blur()")
    assert differences(b, ONE_DESIGN) == [], differences(b, ONE_DESIGN)
    b.shot("one-ready")
    slow[:] = ["suggest"]
    b.js(f"{button}.focus()")
    b.key("Enter")
    asks("توقف")
    b.says("در حال پیشنهاد معادل… اگر خودتان بنویسید، پیشنهاد کنار می‌رود.", ".add-note")
    b.shot("one-asking")
    b.dark(True)
    b.shot("one-asking-dark")
    b.dark(False)
    b.js(f"{button}.focus()")
    slow.clear()
    holds("معادل 14")
    b.says(FOUND_TEXT, ".add-note")
    asks(ASK, False)
    assert examples == ["Mirela Ashdown kept every first version in a locked drawer."], examples
    assert b.stored() == {}
    b.check(f"document.activeElement === {target} && {target}.selectionStart === 0 && {target}.selectionEnd === 8")
    b.shot("one-arrived")
    b.fill(target, "میرلا اشداون")
    b.silent(FOUND_TEXT, ".add")
    b.key("Enter")
    b.lists("Mirela Ashdown")
    b.check("!document.querySelector('.add')")
    assert b.stored()["Mirela Ashdown"].target == "میرلا اشداون"
    free()
    print("selected word, suggestion, change and approval OK", flush=True)

    # A typed word. The button never works without a word or over the user's text.
    b.press("افزودن اصطلاح")
    asks(ASK, False)
    b.fill("document.querySelector('.add input')", "Mirela Ashdown")
    asks(ASK, False)  # it is in the list already
    b.fill("document.querySelector('.add input')", "lamp")
    b.fill(target, "x")
    asks(ASK, False)
    b.fill(target, "")
    fresh()
    b.press(ASK)
    holds("معادل 4")
    assert examples == [""]
    # Typing, another word, another selection and stopping all drop the request.
    b.fill(target, "")
    slow[:] = ["suggest"]
    drops = [lambda: b.fill(target, "چراغ"), lambda: b.fill("document.querySelector('.add input')", "lantern"),
             lambda: b.press("توقف")]
    for i, drop in enumerate(drops):
        fresh()
        b.press(ASK)
        running(first, 1)
        drop()
        free()
        assert len(abandoned) == 1
        time.sleep(.2)
        holds("چراغ" if i == 0 else "")
        asks(ASK, i != 0)
        b.fill(target, "")
    print("the user's text goes first OK", flush=True)

    # No usable answer, Ollama off, a failed request; then the next try works.
    slow.clear()
    unusable.append(1)
    b.press(ASK)
    b.says("پیشنهادی نیامد. خودتان بنویسید یا دوباره تلاش کنید.", ".add-note.bad")
    asks("تلاش دوباره")
    unusable.clear()
    down.append(1)
    b.press("تلاش دوباره")
    b.says("ارتباط با Ollama برقرار نشد. در ترمینال ollama serve را اجرا کنید.", ".add-note.bad")
    b.shot("one-failed")
    for dark in (True, False):
        b.dark(dark)
        assert not b.js(CONTRAST.replace("ROOT", ".add")), b.js(CONTRAST.replace("ROOT", ".add"))
        for width in (1440, 1001, 700, 390):
            b.size(width)
            outside = b.js("""Array.from(document.querySelectorAll('.add *')).filter(e => {
                const r = e.getBoundingClientRect(); return r.width && (r.left < -1 || r.right > innerWidth + 1)}).length""")
            assert outside == 0 and b.js("document.documentElement.scrollWidth <= innerWidth"), (width, outside)
            b.shot(f"one-failed-{'dark' if dark else 'light'}-{width}")
        b.size(1440, 960)
    down.clear()
    replies["/terms/translate"] = 503
    b.press("تلاش دوباره")
    b.says("test-failure", ".add-note.bad")
    replies.clear()
    b.press("تلاش دوباره")
    holds("معادل 7")
    # A failure to add is not hidden by the note about the suggestion.
    replies["/terms"] = 503
    b.press("افزودن و تأیید")
    b.says("test-failure", ".add-note.bad")
    holds("معادل 7")
    replies.clear()
    b.fill(target, "")
    print("failures and trying again OK", flush=True)

    # Another model and back, reading meanwhile, another language, closing the form, leaving the book.
    fresh()
    slow[:] = ["suggest"]
    b.press(ASK)
    running(first, 1)
    b.model(other)
    running(other, 2)
    b.model(first)
    running(first, 3)
    assert [model for model, _ in abandoned] == [first, other], abandoned
    b.section("خواندن")
    slow.clear()
    free()
    b.glossary()
    holds("معادل 7")
    b.fill(target, "")

    def leave(action):
        fresh()
        slow[:] = ["suggest"]
        b.press(ASK)
        running(first, 1)
        action()
        free()
        assert len(abandoned) == 1
        slow.clear()

    leave(lambda: b.language("de"))
    b.language("fa")
    asks(ASK)
    holds("")
    assert len(suggested) == 1  # coming back does not start it again
    leave(lambda: b.press("انصراف", "document.querySelector('.add')"))
    b.press("افزودن اصطلاح")
    b.silent("در حال پیشنهاد", ".add")
    b.fill("document.querySelector('.add input')", "lamp")

    # In the queue behind the reader's own translation, and out of it again.
    async def hold():
        async with model_queue.slot():
            while "hold" in slow:
                await asyncio.sleep(.02)

    fresh()
    slow[:] = ["hold"]
    wait(lambda: running_loop)
    work = asyncio.run_coroutine_threadsafe(hold(), running_loop[0])
    b.press(ASK)
    wait(lambda: model_queue._foreground)
    b.press("توقف")
    wait(lambda: all(waiter.done() for waiter in model_queue._foreground))
    slow.clear()
    work.result(3)
    free()
    assert not suggested

    def library():
        b.js("document.querySelector('#return-library').click()")
        b.press("بازگشت بدون ذخیره", LEAVE)
        b.in_library()

    leave(library)
    print("other models, language, closing and leaving free the model OK", flush=True)


PLACES_DESIGN = {
    ".glossary .stale": {"minHeight": "32px", "marginTop": "2px", "fontSize": "12.5px", "color": "rgb(107, 90, 46)",
                         "borderRadius": "8px"},
    ".glossary .places": {"margin": "10px 0px 4px", "padding": "6px", "borderRadius": "12px",
                          "backgroundColor": "rgb(249, 247, 241)"},
    ".glossary .places li": {"padding": "4px 10px", "gap": "12px"},
    ".glossary .places p": {"fontSize": "13.5px", "color": "rgb(42, 47, 54)", "textOverflow": "ellipsis"},
    ".glossary .places .go": {"height": "40px", "fontSize": "13px", "fontWeight": "600", "color": "rgb(46, 107, 94)"},
}


def mismatch(ws, url, path):
    b = Glossary(ws, url, path)
    index = b.doc()["paragraph_index"]
    paragraphs = [p for n in range(1, 5) for p in index.page(n)]

    def translate(number, text):
        repo = b.doc()["paragraphs"].repo
        key = TranslationKey.for_paragraph(paragraphs[number], "fa")
        repo.save(key, Version(text), expected=repo.read(key).revision)

    def stale(count):
        return f"{persian(count)} بند ترجمه‌شده هنوز این معادل را ندارد"

    b.doc()["glossary"].add("fa", "Harrow", "هَرو")
    b.doc()["glossary"].add("fa", "Tobias Wren", "توبیاس رن")
    translate(2, "در باران تا هارو قدم زدند.")
    translate(3, "بعد هرو درهایش را بست و توبیاس‌رن رفت.")  # both are right, written another way
    translate(6, "هیچ‌کس در هارو نامه را نخوانده بود.")
    b.add_rows(["Mirela Ashdown"], target="میرلا اشداون")
    b.glossary()
    b.silent("هنوز این معادل را ندارد", ".glossary")
    b.tab("تأییدشده", 2)
    b.says(stale(2), ".glossary")
    assert b.js("document.querySelectorAll('.stale').length") == 1
    b.press(stale(2))
    b.check("document.querySelector('.stale').ariaExpanded === 'true'")
    assert b.js("Array.from(document.querySelectorAll('.places li')).map(e => e.innerText.replace(/\\s+/g, ' '))") == [
        "صفحهٔ ۲ در باران تا هارو قدم زدند. رفتن به بند", "صفحهٔ ۴ هیچ‌کس در هارو نامه را نخوانده بود. رفتن به بند"]
    b.js("document.activeElement.blur()")
    assert differences(b, PLACES_DESIGN) == [], differences(b, PLACES_DESIGN)
    b.shot("places")
    b.dark(True)
    b.shot("places-dark")
    b.dark(False)
    b.size(700)
    b.shot("places-700")
    b.size(1440, 960)
    # While the translation is being changed the old count says nothing.
    b.write("Harrow", "هارو")
    b.check("!document.querySelector('.stale')")
    b.in_row("Harrow", "برگرداندن")
    b.says(stale(2), ".glossary")
    b.write("Harrow", "هارو")
    b.key("Enter")
    b.says(stale(1), ".glossary")  # now the third one is the odd one out
    b.write("Harrow", "هرو")
    b.key("Enter")
    b.says(stale(2), ".glossary")
    print("counts follow the translations and the glossary OK", flush=True)

    # To the paragraph: another page first, then the page that is open. Nothing typed is lost.
    b.write("Tobias Wren", "ناتمام")
    if not b.js("!!document.querySelector('.places')"):
        b.press(stale(2))
    b.press("رفتن به بند", "document.querySelectorAll('.places li')[1]")
    b.check("document.querySelector('.paragraph-reader').checkVisibility()")
    b.check("document.getElementById('page-number').value === '۴'")
    pid = paragraphs[6].paragraph_id
    b.check(f"document.activeElement.dataset.pid === '{pid}' && document.activeElement.classList.contains('active')")
    b.check(f"document.querySelector('.pair.active').innerText.includes('هیچ‌کس در هارو')")
    b.glossary()
    b.value("Tobias Wren", "ناتمام")
    b.press("رفتن به بند", "document.querySelectorAll('.places li')[1]")
    b.check(f"document.activeElement.dataset?.pid === '{pid}'")
    for name in ("یک‌درمیان", "فقط ترجمه", "کنار هم"):
        b.mode(name)
        b.glossary()
        b.press("رفتن به بند", "document.querySelectorAll('.places li')[0]")
        first = paragraphs[2].paragraph_id
        b.check(f"document.activeElement.dataset?.pid === '{first}'")
        b.glossary()
        b.press("رفتن به بند", "document.querySelectorAll('.places li')[1]")
        b.check(f"document.activeElement.dataset?.pid === '{pid}'")
    print("to the paragraph and back OK", flush=True)

    # Translating the paragraph again takes it off the list.
    page.FA, fa = "در هرو خوانده نشد.", page.FA
    b.page(4)
    b.press("از اول")
    b.press("ترجمهٔ دوباره", LEAVE)
    b.says("در هرو خوانده نشد", ".pair.active")
    page.FA = fa
    b.glossary()
    b.says(stale(1), ".glossary")
    # A slow and a failed answer never block the list.
    replies["/terms/mismatches"] = "gate"
    b.section("خواندن")
    b.glossary()
    b.value("Tobias Wren", "ناتمام")
    replies.clear()
    b.says(stale(1), ".glossary")
    replies["/terms/mismatches"] = 503
    b.section("خواندن")
    b.glossary()
    b.says("بندهای ناهماهنگ بررسی نشدند. test-failure", ".glossary-alert")
    b.lists("Harrow", "Tobias Wren") if b.sources()[0] == "Harrow" else b.lists("Tobias Wren", "Harrow")
    replies.clear()
    b.press("تلاش دوباره", "document.querySelector('.glossary-alert')")
    b.check("!document.querySelector('.glossary-alert')")
    b.says(stale(1), ".glossary")
    # A long list shows the first ones and the number of the rest.
    from db import glossary as store
    store.PLACES, limit = 1, store.PLACES
    translate(6, "در هارو خوانده نشد.")
    b.section("خواندن")
    b.glossary()
    b.says(stale(2), ".glossary")
    if not b.js("!!document.querySelector('.places')"):
        b.press(stale(2))
    b.says("و ۱ بند دیگر در ادامهٔ کتاب", ".places")
    store.PLACES = limit
    b.language("de")
    b.check("!document.querySelector('.stale')")
    print("new translation, slow and failed answers, long list OK", flush=True)


LOOK_DESIGN = {
    ".quick-look": {"maxWidth": "440px", "padding": "20px", "borderRadius": "14px", "backgroundColor": "rgb(255, 253, 248)"},
    ".quick-look h3": {"fontSize": "15px"},
    ".quick-look .icon": {"width": "44px", "height": "44px"},
    ".quick-look .quoted": {"fontSize": "16px"},
    ".quick-look .answered": {"fontSize": "14px", "color": "rgb(42, 47, 54)"},
    ".quick-look .primary": {"height": "44px", "fontSize": "14px", "borderRadius": "12px", "color": "rgb(255, 253, 248)"},
    ".quick-look .outlined": {"height": "44px", "fontSize": "13.5px", "borderTopColor": "rgb(169, 160, 140)"},
}

# The contrast of every visible text of the glossary with the nearest background below it.
CONTRAST = """(() => {
  const canvas = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
  const rgba = colour => { canvas.clearRect(0, 0, 1, 1); canvas.fillStyle = colour; canvas.fillRect(0, 0, 1, 1);
    return Array.from(canvas.getImageData(0, 0, 1, 1).data); };
  const light = c => c.slice(0, 3).map(v => (v /= 255) <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4)
    .reduce((sum, v, i) => sum + v * [.2126, .7152, .0722][i], 0);
  const bad = [];
  for (const e of document.querySelectorAll('ROOT *')) {
    if (!e.checkVisibility() || e.closest(':disabled')) continue;
    const own = Array.from(e.childNodes).some(n => n.nodeType === 3 && n.textContent.trim()) || (e.matches('input') && e.value);
    if (!own) continue;
    let back = e; while (back && rgba(getComputedStyle(back).backgroundColor)[3] < 250) back = back.parentElement;
    const [a, b] = [light(rgba(getComputedStyle(e).color)), light(rgba(getComputedStyle(back).backgroundColor))];
    const ratio = (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
    if (ratio < 4.5) bad.push(e.className + ' ' + e.innerText?.slice(0, 20) + ' ' + ratio.toFixed(2));
  }
  return bad;
})()"""


def finish(ws, url, path):
    b = Glossary(ws, url, path)

    async def chat(*args):
        return "Mock reply."

    ollama_service.chat_with_context = chat
    look = "document.querySelector('.quick-look')"

    def select(selector, start=0, end=None, index=0):
        """Select part of the text of one element, as the mouse does."""
        b.check(f"!!document.querySelectorAll({json.dumps(selector)})[{index}]")
        b.js(f"""(() => {{const e = document.querySelectorAll({json.dumps(selector)})[{index}];
            const walk = document.createTreeWalker(e, NodeFilter.SHOW_TEXT), nodes = [];
            while (walk.nextNode()) nodes.push(walk.currentNode);
            const range = document.createRange();
            range.setStart(nodes[0], {start}); range.setEnd(nodes.at(-1), {end if end is not None else 'nodes.at(-1).length'});
            getSelection().removeAllRanges(); getSelection().addRange(range);
            e.dispatchEvent(new MouseEvent('mouseup', {{bubbles: true}}))}})()""")
        b.check(f"!!{look}")

    def fields(source, target):
        b.check(f"""JSON.stringify(Array.from(document.querySelectorAll('.add input')).map(e => e.value))
            === {json.dumps(json.dumps([source, target], ensure_ascii=False, separators=(",", ":")), ensure_ascii=False)}""")

    b.press("متن")
    b.press("ترجمهٔ صفحه")
    b.done()
    # From the source text into the field of the term.
    select(".origin .reading-src", 0, 14)
    b.says("Mirela Ashdown", ".quick-look .quoted")
    b.says("Mock reply.", ".quick-look .answered")
    assert differences(b, LOOK_DESIGN) == [], differences(b, LOOK_DESIGN)
    b.shot("look")
    b.dark(True)
    b.shot("look-dark")
    b.dark(False)
    b.press("به واژه‌نامه", look)
    b.check(f"{SHEET}.checkVisibility() && !{look}")
    fields("Mirela Ashdown", "")
    b.check("document.activeElement === document.querySelectorAll('.add input')[1]")
    # From the translation into the field of the translation. The term stays.
    b.section("خواندن")
    select(".destination .reading-fa", 0, 5)
    chosen = b.js(f"{look}.querySelector('.quoted').innerText")
    b.press("به واژه‌نامه", look)
    fields("Mirela Ashdown", chosen)
    b.key("Enter")
    b.check("!document.querySelector('.add')")
    b.lists("Mirela Ashdown")
    assert b.stored()["Mirela Ashdown"].target == chosen
    # A term that exists already is shown by the form.
    b.section("خواندن")
    select(".origin .reading-src", 0, 14)
    b.press("به واژه‌نامه", look)
    b.says("این اصطلاح از قبل در فهرست هست.", ".add")
    b.press("انصراف")
    print("from the source and the translation into the form OK", flush=True)

    # A sentence is too long for the glossary, and the button says why.
    b.section("خواندن")
    select(".origin .reading-src")
    b.press("بستن", look)
    b.check(f"!{look}")
    long = "A sentence that goes on and on until nobody could ever call it a term of a glossary."
    b.js(f"document.querySelector('.origin .reading-src').firstChild.data = {json.dumps(long)}")
    select(".origin .reading-src")
    b.check(f"{b.find('به واژه‌نامه', look).replace('!b.disabled', 'b.disabled')}?.getAttribute('aria-describedby')")
    b.says("برای واژه‌نامه یک نام یا عبارت کوتاه انتخاب کنید، نه یک جملهٔ کامل.", ".quick-look")
    b.shot("look-long")
    b.key("Escape")
    b.check(f"!{look}")
    # The form counts as unsaved work on the way out, and the answer may still be on its way.
    replies["/api/chat"] = "gate"
    select(".origin .reading-src", 0, 10)
    b.press("به واژه‌نامه", look)
    fields("A sentence", "")
    replies.clear()
    b.section("خواندن")
    b.js("document.querySelector('#return-library').click()")
    b.check(f"!!{LEAVE}")
    b.press("انصراف", LEAVE)
    replies["/api/chat"] = 503
    select(".origin .reading-src", 0, 10)
    b.says("test-failure", ".quick-look")
    b.press("به واژه‌نامه", look)
    fields("A sentence", "")
    replies.clear()
    b.press("انصراف")
    print("long text, slow and failed answers OK", flush=True)

    # The unfinished translation of a stopped paragraph is a translation too.
    b.section("خواندن")
    b.page(4)
    b.check("document.querySelector('.origin .reading-src')?.innerText.includes('Harrow')")
    slow[:] = ["Harrow"]
    b.press("ترجمهٔ صفحه")
    b.says("نیمهٔ اول", ".destination .reading-fa")
    b.press("توقف")
    slow.clear()
    b.check("!document.querySelector('.pair.running') && !!document.querySelector('.destination .reading-fa')")
    select(".destination .reading-fa", 0, 5)
    b.press("به واژه‌نامه", look)
    fields("", "نیمهٔ")
    b.press("انصراف")
    b.section("خواندن")
    b.page(1)
    print("from an unfinished translation OK", flush=True)

    # The delete question names the glossary.
    b.js("document.querySelector('header [aria-haspopup=menu]').click()")
    b.press("حذف این سند…", "document.querySelector('[role=menu]')")
    b.says("واژه‌نامه", "[role=alertdialog]")
    b.press("انصراف", LEAVE)

    # Everything by keyboard, with a visible focus.
    b.add_rows(["Harrow", "TMG"], target="معادل")
    index = b.doc()["paragraph_index"]
    repo = b.doc()["paragraphs"].repo
    key = TranslationKey.for_paragraph(index.page(1)[0], "fa")
    repo.save(key, Version("بدون معادل."), expected=repo.read(key).revision)
    b.section("خواندن")
    b.glossary()
    b.tab("تأییدشده", 1)
    b.says("۱ بند ترجمه‌شده هنوز این معادل را ندارد", ".glossary")
    b.js("document.querySelector('.tabs button').focus()")
    names = []
    for _ in range(12):
        name, ring = b.js("""(() => {const e = document.activeElement, s = getComputedStyle(e);
            return [e.getAttribute('aria-label') || e.innerText || e.tagName,
                    s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) >= 2]})()""")
        if name.startswith("۱ بند") and "رفتن" not in "".join(names):
            b.key("Enter")
            b.check("!!document.querySelector('.places')")
        if name.startswith("رفتن به بند"):
            break
        assert ring, ascii(name)
        names.append(name)
        b.key("Tab")
    assert "معادل Mirela Ashdown" in names and name == "رفتن به بند در صفحهٔ ۱", names
    b.key("Enter")
    b.check("document.activeElement.dataset?.pid && document.querySelector('.paragraph-reader').checkVisibility()")
    print("everything by keyboard OK", flush=True)

    # Contrast and width in every tab, both themes and every width.
    b.glossary()
    b.press("افزودن اصطلاح")
    for dark in (False, True):
        b.dark(dark)
        for width in (1440, 1000, 700, 390):
            b.size(width)
            for name in ("برای تأیید", "تأییدشده", "ردشده"):
                b.tab(name)
                time.sleep(.1)
                bad = b.js(CONTRAST.replace("ROOT", ".glossary"))
                assert not bad, (dark, width, ascii(name), bad)
                outside = b.js("""Array.from(document.querySelectorAll('.glossary *')).filter(e => {
                    const r = e.getBoundingClientRect(); return r.width && (r.left < -1 || r.right > innerWidth + 1)}).length""")
                assert outside == 0 and b.js("document.documentElement.scrollWidth <= innerWidth"), (width, outside)
                b.shot(f"finish-{'dark' if dark else 'light'}-{width}-{('new', 'ok', 'no')[('برای تأیید', 'تأییدشده', 'ردشده').index(name)]}")
    b.section("خواندن") if b.js("innerWidth") > 1000 else b.size(1440, 960) or b.section("خواندن")
    select(".origin .reading-src", 0, 6)
    for dark in (True, False):
        b.js(f"document.documentElement.classList.toggle('dark', {str(dark).lower()})")
        assert not b.js(CONTRAST.replace("ROOT", ".quick-look")), b.js(CONTRAST.replace("ROOT", ".quick-look"))
    print("contrast and widths in light and dark OK", flush=True)


running_loop = []


async def remember_loop(*args, original=browser_memory.warm_up, **kwargs):
    """The book loads its model once when it opens: the place to see the server's loop."""
    running_loop[:] = [asyncio.get_running_loop()]
    return await original(*args, **kwargs)


browser_memory.warm_up = remember_loop

PARTS = dict(manual=manual, exits=exits, scan=scan, suggest=suggestions, one=one, mismatch=mismatch, finish=finish)

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    chosen = sys.argv[1:] or list(PARTS)
    if unknown := set(chosen) - set(PARTS):
        sys.exit("Unknown part: " + ", ".join(unknown))
    for name in chosen:
        for state in (asked, abandoned, page.refining, slow, down, replies, read, suggested, examples, unusable):
            state.clear()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
            run(Path(temp), PARTS[name])
