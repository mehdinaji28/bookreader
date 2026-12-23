from ebooklib import epub

from services import epub_service


def _chapter(name: str, paragraphs: list[str]) -> epub.EpubHtml:
    chapter = epub.EpubHtml(title=name, file_name=f"{name}.xhtml", lang="en")
    body = "".join(f"<p>{p}</p>" for p in paragraphs)
    chapter.content = f"<html><body><h1>{name}</h1>{body}</body></html>"
    return chapter


def _make_epub(path, chapters: list[epub.EpubHtml], spine: list[epub.EpubHtml]) -> str:
    book = epub.EpubBook()
    book.set_identifier("test-book")
    book.set_title("Test book")
    book.set_language("en")
    for chapter in chapters:  # the order items are stored in the file
        book.add_item(chapter)
    book.toc = spine
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", *spine]  # the reading order
    epub.write_epub(str(path), book)
    return str(path)


def test_epub_follows_spine_order(tmp_path):
    one = _chapter("One", ["First chapter text."])
    two = _chapter("Two", ["Second chapter text."])
    three = _chapter("Three", ["Third chapter text."])
    # stored as Three, One, Two; read as One, Two, Three
    path = _make_epub(tmp_path / "order.epub", [three, one, two], [one, two, three])

    pages = epub_service.load_epub_pages(path)

    assert len(pages) == 3  # the nav page is left out
    assert [p.splitlines()[0] for p in pages] == ["One", "Two", "Three"]
    assert "First chapter text." in pages[0]


def test_long_chapter_is_split(tmp_path):
    paragraphs = [f"Paragraph {i} " + "word " * 100 for i in range(12)]  # ~600 chars each
    long = _chapter("Long", paragraphs)
    short = _chapter("Short", ["Just one line."])
    path = _make_epub(tmp_path / "long.epub", [long, short], [long, short])

    pages = epub_service.load_epub_pages(path)

    long_pages = pages[:-1]
    assert len(long_pages) > 1
    assert all(len(p) <= epub_service.MAX_PAGE_CHARS for p in long_pages)
    # split only between paragraphs: every paragraph is whole on one page
    for paragraph in paragraphs:
        assert sum(paragraph.strip() in p for p in long_pages) == 1
    assert pages[-1].startswith("Short")


def test_epub_keeps_all_text():
    html = (
        b"<html><body><h1>Ch 1</h1>"
        b"<table><tr><td>Key term</td><td>Definition</td></tr></table>"
        b"<div>Loose text<p>Inside para</p>Tail text</div>"
        b"<dl><dt>Term</dt><dd>Meaning</dd></dl>"
        b"<figure><img src='a.png'/><figcaption>Figure caption</figcaption></figure>"
        b"<p>line1<br/>line2</p>"
        b"<p>Some <em>inline</em> words</p>"
        b"</body></html>"
    )

    text = "\n\n".join(epub_service._paragraphs(html))

    for piece in ["Ch 1", "Key term", "Definition", "Loose text", "Inside para",
                  "Tail text", "Term", "Meaning", "Figure caption"]:
        assert piece in text
    assert "line1\nline2" in text  # <br/> keeps its line break
    assert "Some inline words" in text  # inline tags do not break a paragraph
