"""Run python backend/tests/browser_subject.py after building frontend/dist.
Requires Chrome (or TEST_CHROME), like browser_memory. Fake model, synthetic PDF,
temporary storage. Add one part (pick, look, saving, exits, work) to run it alone; the
parts can run side by side. Set SHOTS to a folder to save screenshots.
"""
import json
import logging
from pathlib import Path
import sys
import tempfile
import time

from browser_book_page import abandoned, asked, main, replies, run, slow, translate, wait
import browser_book_page as page
from browser_glossary import CONTRAST, Glossary, LEAVE, WARNS, differences
from conftest import TEST_DOCS
from services import ollama_service
from services.subjects import SUBJECTS

NAMES = ["نامشخص"] + [name for name, _ in SUBJECTS.values()]
KEYS = [None] + list(SUBJECTS)
MENU = "document.querySelector('header [role=menu]')"
OPENER = "document.querySelector('header [aria-haspopup=menu][title]')"
BAR = "[role=alert]:not(header *)"  # the menu has alerts of its own
SAVED = "ذخیره شد. از ترجمهٔ بعدی به کار می‌رود و ترجمه‌های آماده عوض نمی‌شوند."
IDLE = "مدل معنای هر واژه را متناسب با این موضوع انتخاب می‌کند. ترجمه‌های آماده عوض نمی‌شوند."

posted = []  # the subject of every save request that reached the server
told = []  # [text, subject] of every translation request
lost = []  # not empty: the answer of a save is dropped after the database has it


class Watch:
    """Notes the saves in the order they arrive. Not `@app.middleware("http")`, see FailTwice."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].endswith("/subject"):
            return await self.app(scope, receive, send)
        message = await receive()
        posted.append(json.loads(message["body"])["subject"])
        sent = []

        async def again():
            return sent.pop() if sent else await receive()

        sent.append(message)

        async def drop(answer):
            raise ConnectionResetError

        await self.app(scope, again, drop if lost else send)


main.app.add_middleware(Watch)


def quiet_drops():
    """The server logs the answers that are dropped on purpose. Everything else is still shown."""
    logging.getLogger("uvicorn.error").addFilter(lambda r: not (r.exc_info and r.exc_info[0] is ConnectionResetError))


async def noted_translate(text, *args, subject=None, **kwargs):
    told.append([text, subject])
    async for token in translate(text, *args, **kwargs):
        yield token


class Subject(Glossary):
    def __init__(self, ws, url, path):
        super().__init__(ws, url, path)
        self.ws = ws
        ollama_service.stream_translate = noted_translate

    def stored(self, name="sample.pdf"):
        from sqlalchemy import text
        with main.app.state.db.session() as session:
            return session.scalar(text("select subject from books where name = :name"), {"name": name})

    def menu(self):
        self.closed()
        self.js(f"{OPENER}.click()")
        self.check(f"{MENU}?.ariaLabel === 'سند'")

    def subjects(self):
        self.menu()
        self.press("موضوع کتاب", MENU)
        self.check(f"{MENU}?.ariaLabel === 'موضوع کتاب' && {MENU}.querySelectorAll('[role=menuitemradio]').length === 9")

    def pick(self, key):
        self.press(NAMES[KEYS.index(key)], MENU)

    def chosen(self, key):
        self.check(f"Array.from({MENU}.querySelectorAll('[aria-checked=true]')).map(e => e.innerText.trim()).join()"
                   f" === '{NAMES[KEYS.index(key)]}'")

    def under_title(self, key):
        end = " · " + NAMES[KEYS.index(key)] if key else ""
        self.check(f"/^صفحهٔ [۰-۹]+ از [۰-۹]+{end}$/.test({OPENER}.innerText.split('\\n').at(-1).trim())")

    def closed(self):
        self.js(f"{MENU} && {OPENER}.click()")
        self.check(f"!{MENU}")


def pick(ws, url, path):
    b = Subject(ws, url, path)
    b.under_title(None)
    b.menu()
    assert b.js(f"Array.from({MENU}.querySelectorAll('button')).map(e => e.innerText.replace(/\\s+/g, ' ').trim())") == [
        "خواندن", "واژه‌نامهٔ این کتاب", "موضوع کتاب نامشخص", "باز کردن سند تازه…", "حذف این سند…"]
    b.subjects()
    assert b.js(f"Array.from({MENU}.querySelectorAll('[role=menuitemradio]')).map(e => e.innerText.trim())") == NAMES
    b.chosen(None)
    b.says(IDLE, "header [role=menu]")
    # A real mouse click.
    b.click("header [role=menuitemradio]", KEYS.index("psychology"))
    b.says(SAVED, "header [role=menu]")
    b.chosen("psychology")
    b.under_title("psychology")
    assert b.stored() == "psychology" and posted == ["psychology"]
    b.pick("psychology")  # sent again: another window may have changed it
    wait(lambda: posted == ["psychology"] * 2)
    b.says(SAVED, "header [role=menu]")
    b.chosen("psychology")
    b.press("موضوع کتاب، برگشت به منوی سند", MENU)
    b.check(f"{MENU}.innerText.includes('روان‌شناسی') && document.activeElement.ariaHasPopup === 'menu'")
    b.subjects()
    b.says(IDLE, "header [role=menu]")  # the message was seen
    b.closed()
    print("picking with the mouse OK", flush=True)

    # Keyboard only: open, go to the row, open the list, pick, go back, close.
    b.js(f"{OPENER}.focus()")
    b.key("ArrowDown")
    b.check("document.activeElement.innerText === 'خواندن'")
    b.key("ArrowDown")
    b.key("ArrowDown")
    b.check("document.activeElement.ariaHasPopup === 'menu' && !!document.activeElement.closest('[role=menu]')")
    b.key("Enter")
    b.check("document.activeElement.ariaChecked === 'true' && document.activeElement.innerText.trim() === 'روان‌شناسی'")
    b.key("ArrowDown")
    b.key("Enter")
    b.says(SAVED, "header [role=menu]")
    assert b.stored() == "ai"
    b.check("document.activeElement.innerText.trim() === 'هوش مصنوعی و کامپیوتر'")
    b.key("ArrowRight")
    b.check(f"{MENU}.ariaLabel === 'سند' && document.activeElement.ariaHasPopup === 'menu'")
    b.key("ArrowLeft")
    b.check(f"{MENU}.ariaLabel === 'موضوع کتاب'")
    for _ in range(KEYS.index("ai") + 1):
        b.key("ArrowUp")
    b.check("document.activeElement.ariaLabel?.includes('برگشت')")
    b.key("Enter")
    b.check(f"{MENU}.ariaLabel === 'سند'")
    b.key("Escape")
    b.check(f"!{MENU} && document.activeElement === {OPENER}")
    b.js(f"{OPENER}.click()")
    b.key("Tab")
    b.check(f"!{MENU}")
    print("picking with the keyboard OK", flush=True)

    # It stays: from the library, after a reload, and in the same file opened again.
    b.js("document.querySelector('#return-library').click()")
    b.in_library()
    b.from_library()
    b.under_title("ai")
    b.open(2)
    b.under_title("ai")
    b.subjects()
    b.chosen("ai")
    b.pick(None)
    b.says(SAVED, "header [role=menu]")
    b.under_title(None)
    assert b.stored() is None
    b.closed()
    b.open(2)
    b.under_title(None)
    # Another book has its own.
    b.subjects()
    b.pick("history")
    b.under_title("history")
    b.closed()
    b.choose(TEST_DOCS / "sample.docx")
    b.check(f"{OPENER}?.innerText.includes('sample.docx')")
    b.under_title(None)
    assert (b.stored(), b.stored("sample.docx")) == ("history", None)
    print("a subject stays with its book OK", flush=True)
    arrows(b, url)


# Values of the approved artboard project/SubjectPage.dc.html.
DESIGN = {
    "header [role=menu]": {"width": "300px", "paddingTop": "6px", "borderTopLeftRadius": "14px",
                           "backgroundColor": "rgb(255, 253, 248)", "borderTopColor": "rgb(216, 209, 194)"},
    "header [data-back]": {"minHeight": "44px", "fontSize": "13.5px", "fontWeight": "700", "gap": "10px"},
    "header [role=menuitemradio]": {"minHeight": "44px", "padding": "4px 12px", "fontSize": "13.5px",
                                    "borderTopLeftRadius": "8px", "color": "rgb(30, 35, 41)"},
    "header [aria-checked=true]": {"color": "rgb(46, 107, 94)", "fontWeight": "600"},
    "header [aria-checked=true] span": {"width": "18px", "height": "18px"},
}
SAY = {"fontSize": "12.5px", "lineHeight": "22.5px", "padding": "6px 12px 4px", "minHeight": "52px"}


def look(ws, url, path):
    b = Subject(ws, url, path)
    b.menu()
    print(differences(b, {
        "header [role=menu]": DESIGN["header [role=menu]"],
        "header [role=menu] [aria-current]": {"color": "rgb(46, 107, 94)", "fontWeight": "600"},
        "header [role=menu] [aria-haspopup]": {"minHeight": "44px", "fontSize": "13.5px", "gap": "10px"},
        "header [role=menu] [aria-haspopup] span": {"fontSize": "12.5px", "color": "rgb(94, 101, 115)"}}), flush=True)
    b.shot("main")
    b.subjects()
    b.pick("psychology")
    b.says(SAVED, "header [role=menu]")
    print(differences(b, DESIGN | {"header [role=menu] [role=status]": SAY | {"color": "rgb(46, 107, 94)"}}), flush=True)
    b.shot("saved")
    replies["/subject"] = "gate"
    b.pick("philosophy")
    b.check(f"!!{MENU}.querySelector('.spinner')")
    print(differences(b, {"header [role=menu] [role=status]": SAY | {"color": "rgb(74, 82, 96)"},
                          "header .spinner": {"width": "14px", "height": "14px", "animationDuration": "0.8s",
                                              "borderTopColor": "rgb(46, 107, 94)",
                                              "borderBottomColor": "rgb(216, 209, 194)"}}), flush=True)
    b.shot("saving")
    b.send("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "reduce"}])
    b.check("getComputedStyle(document.querySelector('header .spinner')).animationName === 'none'")
    b.send("Emulation.setEmulatedMedia", features=[])
    replies["/subject"] = 503
    b.check(f"!!{MENU}.querySelector('[role=alert]')")
    print(differences(b, {
        "header [role=alert]": {"fontSize": "12.5px", "padding": "10px 12px", "borderTopLeftRadius": "10px", "gap": "6px",
                                "backgroundColor": "rgb(251, 239, 234)", "color": "rgb(142, 59, 38)",
                                "borderTopColor": "rgb(232, 201, 191)"},
        "header [role=alert] button": {"minHeight": "44px", "fontSize": "13px", "fontWeight": "600",
                                       "padding": "4px 14px", "backgroundColor": "rgb(255, 253, 248)"}}), flush=True)
    # The error, the longest state, in both themes and every width: readable and inside the window.
    for dark in (False, True):
        b.js(f"document.documentElement.classList.toggle('dark', {str(dark).lower()})")
        for width, height in ((1440, 900), (700, 900), (390, 780), (390, 480), (340, 640)):
            b.size(width, height)
            bad = b.js(CONTRAST.replace("ROOT", "header [role=menu]"))
            assert not bad, (dark, width, ascii(bad))
            box = b.js(f"(() => {{const r = {MENU}.getBoundingClientRect(); return [r.left, r.right, r.bottom]}})()")
            assert box[0] >= 0 and box[1] <= width and box[2] <= height, (width, height, box)
            assert b.js("document.documentElement.scrollWidth <= innerWidth"), width
            cut = b.js(f"Array.from({MENU}.querySelectorAll('*')).filter(e => e.scrollWidth > e.clientWidth + 1 && e.clientWidth).length")
            assert cut == 0, (width, cut)
            b.js(f"{MENU}.querySelector('[role=alert] button').scrollIntoView()")
            b.shot(f"error-{'dark' if dark else 'light'}-{width}-{height}")
    replies.clear()
    print("the approved look, both themes and every width OK", flush=True)


def arrows(b, url):
    """The arrow keys move in the menu and never turn the page of the book. Needs two pages."""
    b.send("Page.navigate", url=url)
    time.sleep(.35)
    b.check("!!document.querySelector('input[type=file]')")
    b.choose(TEST_DOCS / "sample-2pages.pdf")

    def at(page):
        time.sleep(.3)  # a page that turns by mistake needs a moment
        b.check(f"{OPENER}?.innerText.includes('صفحهٔ {page} از ۲') && !!document.querySelector('[data-pid]')")

    for page in "۱۲":
        at(page)
        b.menu()
        b.js(f"{MENU}.querySelector('[aria-haspopup]').focus()")
        b.key("ArrowLeft")
        b.check(f"{MENU}?.ariaLabel === 'موضوع کتاب'")
        at(page)
        b.key("ArrowLeft")  # does nothing in the list
        at(page)
        b.key("ArrowRight")
        b.check(f"{MENU}?.ariaLabel === 'سند' && document.activeElement.ariaHasPopup === 'menu'")
        at(page)
        b.key("ArrowRight")  # does nothing in the menu
        at(page)
        b.closed()
        # Without the menu the same keys turn the page.
        b.js("document.activeElement.blur()")
        b.key("ArrowLeft" if page == "۱" else "ArrowRight")
        at("۲" if page == "۱" else "۱")
    print("arrow keys in the menu OK", flush=True)


def saving(ws, url, path):
    b = Subject(ws, url, path)
    b.subjects()
    replies["/subject"] = "gate"
    b.pick("history")
    b.says("در حال ذخیره…", "header [role=menu] [role=status]")
    b.chosen("history")
    b.check(f"!!{MENU}.querySelector('[aria-checked=true] .spinner')")
    b.under_title(None)  # not yet
    assert b.stored() is None and b.js(WARNS)
    # Closing the menu does not hide a running save.
    b.closed()
    b.subjects()
    b.says("در حال ذخیره…", "header [role=menu]")
    replies.clear()
    b.says(SAVED, "header [role=menu]")
    b.under_title("history")
    assert b.stored() == "history" and not b.js(WARNS)
    print("a slow save OK", flush=True)

    replies["/subject"] = 503
    b.pick("philosophy")
    b.says("موضوع «فلسفه» ذخیره نشد. موضوع کتاب همان «تاریخ» است.", "header [role=alert]")
    b.chosen("history")
    b.under_title("history")
    b.press("تلاش دوباره", MENU)  # fails again
    b.check(f"!!{MENU}.querySelector('[role=alert]')")
    assert b.stored() == "history"
    replies.clear()
    b.press("تلاش دوباره", MENU)
    b.says(SAVED, "header [role=menu]")
    b.check("document.activeElement.innerText.trim() === 'فلسفه'")  # the button is gone, the focus is not
    b.under_title("philosophy")
    assert b.stored() == "philosophy"
    # Instead of trying again the user may stay with the old one, or leave the message.
    replies["/subject"] = 503
    b.pick("ai")
    b.check(f"!!{MENU}.querySelector('[role=alert]')")
    b.closed()
    b.subjects()
    b.says(IDLE, "header [role=menu]")
    b.chosen("philosophy")
    replies.clear()
    print("a failed save and trying again OK", flush=True)

    # The list is not on the screen when the save fails.
    replies["/subject"] = "gate"
    b.pick("ai")
    b.closed()
    replies["/subject"] = 503
    b.says("موضوع «هوش مصنوعی و کامپیوتر» ذخیره نشد. موضوع کتاب همان «فلسفه» است.")
    replies.clear()
    b.js("document.querySelector('[role=alert] button').click()")
    b.subjects()
    b.says(IDLE, "header [role=menu]")

    # The answer is lost after the database has the subject: say what is true.
    quiet_drops()
    lost.append(1)
    b.pick("science")
    b.says(SAVED, "header [role=menu]")
    b.under_title("science")
    assert b.stored() == "science"
    lost.clear()
    # Nobody can say what was saved.
    replies.update({"/subject": 503, "/info": 503})
    b.pick("ai")
    b.says("ذخیرهٔ موضوع «هوش مصنوعی و کامپیوتر» تأیید نشد: test-failure", "header [role=alert]")
    replies.clear()
    b.press("تلاش دوباره", MENU)
    b.says(SAVED, "header [role=menu]")
    print("the message says what was really saved OK", flush=True)

    # The database has the new subject, but the page could not learn it: the old one, which
    # still has the check mark, must be sent again. In the list and in the error bar.
    for new, in_list in (("history", True), ("economics", False)):
        lost.append(1)
        replies.update({"/subject": "gate", "/info": 503})
        b.pick(new)
        if not in_list:
            b.closed()
        del replies["/subject"]
        b.says(f"ذخیرهٔ موضوع «{NAMES[KEYS.index(new)]}» تأیید نشد")
        assert b.stored() == new
        lost.clear()
        replies.clear()
        if in_list:
            b.closed()
        else:
            b.js("document.querySelector('[role=alert] button').click()")
        b.subjects()
        b.says(IDLE, "header [role=menu]")
        b.chosen("ai")
        posted.clear()
        b.pick("ai")
        b.says(SAVED, "header [role=menu]")
        b.under_title("ai")
        assert b.stored() == "ai" and posted == ["ai"], posted
    print("a save with an unknown result OK", flush=True)

    # Another window of the book changed the subject. This one still shows `ai` with a check mark.
    elsewhere = next(iter(main.documents.values()))["storage"].set_subject
    elsewhere("history")
    b.under_title("ai")
    posted.clear()
    b.pick("ai")
    b.says(SAVED, "header [role=menu]")
    wait(lambda: b.stored() == "ai" and posted == ["ai"])
    b.under_title("ai")
    # Slow, and clicked twice: one request is enough.
    elsewhere("history")
    posted.clear()
    replies["/subject"] = "gate"
    b.pick("ai")
    b.pick("ai")
    b.says("در حال ذخیره…", "header [role=menu]")
    assert b.stored() == "history"
    replies.clear()
    b.says(SAVED, "header [role=menu]")
    assert b.stored() == "ai" and posted == ["ai"], posted
    # Failed: the page shows what the book really has now.
    elsewhere("history")
    replies["/subject"] = 503
    b.pick("ai")
    b.says("موضوع «هوش مصنوعی و کامپیوتر» ذخیره نشد. موضوع کتاب همان «تاریخ» است.", "header [role=alert]")
    b.chosen("history")
    b.under_title("history")
    replies.clear()
    b.press("تلاش دوباره", MENU)
    b.says(SAVED, "header [role=menu]")
    b.under_title("ai")
    assert b.stored() == "ai"
    print("a subject changed in another window OK", flush=True)

    # Several quick picks: the last one wins, on the page and in the database.
    posted.clear()
    replies["/subject"] = "gate"
    b.pick("fiction")
    wait(lambda: posted == ["fiction"])
    b.pick("medicine")
    b.pick("history")
    b.chosen("history")
    time.sleep(.3)
    replies.clear()
    b.says(SAVED, "header [role=menu]")
    b.chosen("history")
    b.under_title("history")
    assert b.stored() == "history" and posted == ["fiction", "history"], posted
    # The first one fails, the last one is saved: no error is left behind.
    replies["/subject"] = "gate"
    b.pick("fiction")
    b.pick("ai")
    replies["/subject"] = 503
    b.check(f"!!{MENU}.querySelector('[role=alert]')")
    b.says("موضوع «هوش مصنوعی و کامپیوتر» ذخیره نشد. موضوع کتاب همان «تاریخ» است.", "header [role=alert]")
    replies["/subject"] = "gate"
    b.pick("fiction")
    b.pick("history")  # back to the stored one while the other is on its way
    replies.clear()
    b.says(SAVED, "header [role=menu]")
    b.under_title("history")
    assert b.stored() == "history"
    print("quick picks keep the last one OK", flush=True)

    # The list itself cannot be read.
    replies["/api/subjects"] = 503
    b.closed()
    b.open(2)
    b.js(f"{OPENER}.click()")
    b.press("موضوع کتاب", MENU)
    b.says("فهرست موضوع‌ها گرفته نشد: test-failure", "header [role=alert]")
    replies.clear()
    b.press("تلاش دوباره", MENU)
    b.chosen("history")
    b.check(f"{MENU}.contains(document.activeElement)")
    b.under_title("history")
    print("a list that cannot be read OK", flush=True)


def exits(ws, url, path):
    """Every way out during a slow save, and with one that fails."""
    b = Subject(ws, url, path)

    def start(key, answer="gate"):
        b.subjects()
        replies["/subject"] = answer
        b.pick(key)
        b.check(f"!!{MENU}.querySelector('.spinner')")

    def by_button():
        b.js("document.querySelector('#return-library').click()")

    def by_navigation():
        b.js("document.querySelector('nav button[title=کتابخانه]').click()")

    for leave, first, last in ((by_button, "history", "ai"), (by_navigation, "fiction", "science")):
        start(first)
        b.pick(last)
        leave()
        time.sleep(.3)
        assert b.js("!!document.querySelector('[data-pid]')")  # waits for the answer
        replies.clear()
        b.in_library()
        assert b.stored() == last
        b.from_library()
        b.under_title(last)
        start("medicine")
        leave()
        replies["/subject"] = 503
        b.in_library()
        b.says(f"موضوع «پزشکی و سلامت» ذخیره نشد. موضوع کتاب همان «{NAMES[KEYS.index(last)]}» است.")
        replies.clear()
        b.from_library()
        b.under_title(last)
    print("library button and side navigation OK", flush=True)

    # The new document cannot be opened: the book stays, with every message that is true.
    for new, save_fails in (("medicine", False), ("history", True)):
        start(new)
        replies["/upload"] = 500
        b.choose(TEST_DOCS / "sample.docx")
        time.sleep(.3)
        if save_fails:
            replies["/subject"] = 503
        else:
            del replies["/subject"]
        b.says("test-failure", BAR)
        if save_fails:
            b.says("موضوع «تاریخ» ذخیره نشد. موضوع کتاب همان «پزشکی و سلامت» است. test-failure", BAR)
        else:
            b.silent("ذخیره نشد")
        b.check(f"{OPENER}?.innerText.includes('sample.pdf') && !!document.querySelector('[data-pid]')")
        b.closed()
        b.under_title("medicine")
        assert b.stored() == "medicine"
        replies.clear()
        b.js(f"document.querySelector('{BAR} button').click()")
    # The reading position goes the same way.
    replies.update({"/position": 503, "/upload": 500})
    b.click("[data-pid]", 1)
    b.choose(TEST_DOCS / "sample.docx")
    b.says("آخرین موقعیت مطالعه ثبت نشد: test-failure test-failure", BAR)
    replies.clear()
    b.js(f"document.querySelector('{BAR} button').click()")
    print("a new document that cannot be opened OK", flush=True)

    start("history")
    b.choose(TEST_DOCS / "sample.docx")
    time.sleep(.3)
    assert b.js(f"{OPENER}.innerText.includes('sample.pdf')")
    replies.clear()
    b.check(f"{OPENER}?.innerText.includes('sample.docx')")
    b.under_title(None)
    assert (b.stored(), b.stored("sample.docx")) == ("history", None)
    b.closed()
    b.subjects()
    b.chosen(None)
    b.says(IDLE, "header [role=menu]")
    # Failed, with the new document already chosen.
    b.closed()
    start("ai")
    b.choose(b.path)
    replies["/subject"] = 503
    b.check(f"{OPENER}?.innerText.includes('sample.pdf')")
    b.says("موضوع «هوش مصنوعی و کامپیوتر» ذخیره نشد. موضوع کتاب همان «نامشخص» است.")
    b.under_title("history")
    replies.clear()
    print("a new document OK", flush=True)

    # Closing the tab: the browser warns, and the reload shows what the database has.
    start("philosophy")
    assert b.js(WARNS)
    b.send("Page.enable")
    b.click("header [role=menu] [data-back]")  # Chrome shows its warning only after a real click
    b.ws.send(json.dumps({"id": 2, "method": "Page.navigate", "params": {"url": url}}))
    while json.loads(b.ws.recv(timeout=6)).get("method") != "Page.javascriptDialogOpening":
        pass
    b.send("Page.handleJavaScriptDialog", accept=True)
    b.send("Page.disable")
    b.open(2)
    b.under_title("history")
    replies.clear()
    time.sleep(.3)
    assert b.stored() == "history"
    print("closing the tab OK", flush=True)

    # Deleting the book during the save. The next book gets the same id in the database.
    start("philosophy")
    b.press("موضوع کتاب، برگشت به منوی سند", MENU)
    b.press("حذف این سند…", MENU)
    b.press("انصراف", LEAVE)
    b.menu()
    b.press("حذف این سند…", MENU)
    b.press("حذف کن", LEAVE)
    b.check("document.querySelectorAll('.library-card').length === 1")
    b.choose(b.path)
    b.check("document.querySelectorAll('[data-pid]').length === 2")
    b.under_title(None)
    replies.clear()
    time.sleep(.4)
    b.under_title(None)
    b.silent("ذخیره نشد")
    b.silent("تأیید نشد")
    assert b.stored() is None
    b.subjects()
    b.chosen(None)
    print("deleting OK", flush=True)


def work(ws, url, path):
    """An open edit and a running translation do not notice a pick."""
    b = Subject(ws, url, path)
    first, second = b.js("Array.from(document.querySelectorAll('[data-pid]')).map(r => r.dataset.pid)")
    texts = [p.text for p in b.doc()["paragraph_index"].page(1)]
    slow.append(texts[0])
    b.press("ترجمهٔ صفحه")
    wait(lambda: told == [[texts[0], None]])
    b.subjects()
    b.pick("psychology")
    b.says(SAVED, "header [role=menu]")
    b.closed()
    assert not abandoned
    slow.clear()
    b.done()
    assert told == [[texts[0], None], [texts[1], "psychology"]] and not abandoned
    print("a running translation goes on, the next paragraph has the subject OK", flush=True)

    before = b.js("document.querySelector('.book-rows').innerText")
    b.js("document.querySelector(\"button[aria-label='کارهای صفحه']\").click()")
    b.press("ویرایش صفحه")
    b.type_in(0, "ویرایش نیمه‌کاره")
    b.subjects()
    replies["/subject"] = "gate"
    b.pick("fiction")
    b.type_in(0, "ویرایش نیمه‌کارهٔ تازه")  # typing on during the save
    replies.clear()
    b.says(SAVED, "header [role=menu]")
    b.closed()
    b.check("document.querySelector('.book-rows textarea').value === 'ویرایش نیمه‌کارهٔ تازه'")
    # With an unsaved edit the way out asks first, and the subject is still saved.
    b.subjects()
    replies["/subject"] = "gate"
    b.pick("ai")
    b.js("document.querySelector('#return-library').click()")
    b.press("انصراف", LEAVE)
    b.check("document.querySelector('.book-rows textarea').value === 'ویرایش نیمه‌کارهٔ تازه'")
    b.js("document.querySelector('#return-library').click()")
    b.press("ذخیره و بازگشت", LEAVE)
    replies.clear()
    b.in_library()
    assert b.stored() == "ai"
    b.from_library()
    b.says("ویرایش نیمه‌کارهٔ تازه", ".book-rows")
    assert before and len(told) == 2  # nothing was translated again
    print("an open edit is not harmed OK", flush=True)


PARTS = dict(pick=pick, look=look, saving=saving, exits=exits, work=work)

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    chosen = sys.argv[1:] or list(PARTS)
    if unknown := set(chosen) - set(PARTS):
        sys.exit("Unknown part: " + ", ".join(unknown))
    for name in chosen:
        for state in (asked, abandoned, page.refining, slow, replies, posted, told, lost):
            state.clear()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
            run(Path(temp), PARTS[name])
