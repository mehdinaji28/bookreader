"""Run python backend/tests/browser_glossary.py after building frontend/dist.
Requires Chrome (or TEST_CHROME), like browser_memory. Fake model, synthetic PDF,
temporary storage. Add one part (manual, exits, scan, suggest) to run it alone; the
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


async def suggest(items, language, model):
    """Like the real one: the request waits in the background queue and holds the only slot."""
    terms = [item["term"] for item in items.values()]
    async with model_queue.slot(background=True):
        suggested.append([model, terms])
        if down:
            raise httpx.ConnectError("refused")
        try:
            while "suggest" in slow or "second" in slow and len(suggested) == 2:
                await asyncio.sleep(.05)
        except asyncio.CancelledError:
            abandoned.append([model, terms])
            raise
        return {key: "" if item["term"] == "TMG" else "معادل " + str(len(item["term"])) for key, item in items.items()}


browser_memory.delete_errors.clear()  # that test's own failures
service.passages_of = noted_passages
main.scan_book = held_scan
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


def differences(b):
    return b.js(f"""Object.entries({json.dumps(DESIGN)}).flatMap(([where, wanted]) => {{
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
    print("adding, duplicates and failure OK", flush=True)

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

    # Changing the mind: stop, another model, back to the first one, leaving the book.
    def start():
        b.add_rows([f"Next {letter}{len(suggested)}" for letter in "ABC"])
        b.section("خواندن")
        b.glossary()
        abandoned.clear()
        suggested.clear()

    def running(model):
        wait(lambda: suggested and suggested[-1][0] == model)

    def free():
        wait(lambda: not model_queue._busy and not model_queue._background)

    start()
    slow[:] = ["suggest"]
    b.press("پیشنهاد معادل برای ۳ اصطلاح")
    running("qwen3:4b-instruct")
    b.press("توقف")
    free()
    assert len(abandoned) == 1
    b.press("پیشنهاد معادل برای ۳ اصطلاح")
    running("qwen3:4b-instruct")
    b.model("other:4b")
    running("other:4b")
    assert len(abandoned) == 2
    b.model("qwen3:4b-instruct")
    running("qwen3:4b-instruct")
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


running_loop = []


async def remember_loop(*args, original=browser_memory.warm_up, **kwargs):
    """The book loads its model once when it opens: the place to see the server's loop."""
    running_loop[:] = [asyncio.get_running_loop()]
    return await original(*args, **kwargs)


browser_memory.warm_up = remember_loop

PARTS = dict(manual=manual, exits=exits, scan=scan, suggest=suggestions)

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    chosen = sys.argv[1:] or list(PARTS)
    if unknown := set(chosen) - set(PARTS):
        sys.exit("Unknown part: " + ", ".join(unknown))
    for name in chosen:
        for state in (asked, abandoned, page.refining, slow, down, replies, read, suggested):
            state.clear()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
            run(Path(temp), PARTS[name])
