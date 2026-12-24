import pytest

from pdf_fixtures import make_pdf
from services import pdf_service


@pytest.mark.parametrize("size,font", [(22, "helv"), (12, "hebo")])
def test_preserves_prominent_numbered_titles_without_folios(tmp_path, size, font):
    path = make_pdf(tmp_path, [
        [(40, 45, f"Unit | {n}", size, font), (40, 150, "Body text.")]
        for n in range(1, 4)
    ])
    assert pdf_service.get_pdf_page_text(path, 2).split() == ["Unit", "|", "2", "Body", "text."]


@pytest.mark.parametrize("label", ["Series    {}", "{}    Series", "Series | {}"])
def test_ambiguous_values_with_separate_page_label(tmp_path, label):
    path = make_pdf(tmp_path, [
        [(40, 45, label.format(n + 50)), (40, 150, "Body text."), (500, 780, f"Page {n}")]
        for n in range(1, 4)
    ])
    assert pdf_service.get_pdf_page_text(path, 2).split() == (label.format(52) + " Body text.").split()


def test_preserves_sequential_inline_totals_beside_folios(tmp_path):
    path = make_pdf(tmp_path, [
        [(40, 750, f"Total    {n + 50}"), (540, 750, str(n))]
        for n in range(1, 4)
    ])
    assert pdf_service.get_pdf_page_text(path, 2) == "Total    52"


@pytest.mark.parametrize("spaces", [4, 2])
def test_preserves_paragraph_after_indented_list(tmp_path, spaces):
    text = "    1. First\n    2. Second\n" + " " * spaces + "A new paragraph."
    assert clean(tmp_path, text) == "1. First\n2. Second\n\nA new paragraph."


def test_indented_list_uses_relative_spacing(tmp_path):
    text = "    1. First\n        continued\n    2. Second\n    New paragraph."
    assert clean(tmp_path, text) == "1. First continued\n2. Second\n\nNew paragraph."


def test_indented_list_uses_relative_coordinates(tmp_path):
    path = make_pdf(tmp_path, [[
        (60, 100, "1. First"), (78, 114, "continued"), (60, 128, "2. Second"),
        (60, 142, "New paragraph."),
    ]])
    assert pdf_service.read_structure(path, 1).clean_text == (
        "1. First continued\n2. Second\n\nNew paragraph."
    )


@pytest.mark.parametrize("title", [
    ["A large chapter title", "on two lines"],
    ["A chapter", "title spanning", "three lines"],
])
def test_detects_multiline_heading_on_sparse_page(tmp_path, title):
    rows = [(40, 100 + i * 26, text, 24, "helv") for i, text in enumerate(title)]
    blocks = classify(tmp_path, rows + [(40, 115 + len(title) * 26, "Body.")])
    assert [(line.text, block.kind) for block in blocks for line in block.lines] == [
        *((text, "heading") for text in title), ("Body.", "body")
    ]


def test_wrapped_body_and_distant_footnote_stay_body(tmp_path):
    blocks = classify(tmp_path, [(40, 100, "A long opening"), (40, 116, "paragraph"),
                                 (40, 750, "Note", 8, "helv")])
    assert blocks[0].kind == "body"
    assert blocks[0].clean_text == "A long opening paragraph"


def test_joins_hyphenated_number_before_sentence_period(tmp_path):
    left, right = "Patients had COVID-", "19. The study continued."
    expected = "Patients had COVID-19. The study continued."
    assert clean(tmp_path, left + "\n" + right) == expected
    pages = linked(tmp_path, left, right)
    assert pdf_service.logical_paragraph(pages, 1, 0).text == expected
    assert [p.clean_text for p in pages] == [left, right]


@pytest.mark.parametrize("left", ["The previous study ended.", "Other results -"])
def test_keeps_real_numbered_item_separate(tmp_path, left):
    right = "19. The study continued."
    assert clean(tmp_path, left + "\n" + right) == left + "\n\n" + right
    a, b = linked(tmp_path, left, right)
    assert a.continues_to_next is None and b.continues_from_previous is None


@pytest.mark.parametrize("padding", [0, 4])
def test_reconstructs_code_indentation_from_coordinates(tmp_path, padding):
    rows = [(40, 100, "def price(x):"), (60, 116, " " * padding + "if x:"),
            (80, 132, " " * (2 * padding) + "return x"),
            (60, 148, " " * padding + "return 0"), (40, 180, "Explanation.")]
    page = pdf_service.read_structure(make_pdf(tmp_path, [rows]), 1)
    assert page.clean_text == (
        "def price(x):\n    if x:\n        return x\n    return 0\n\nExplanation."
    )
    assert page.blocks[0].lines[0].text == "def price(x):"
    assert " " * padding + "if x:" in page.raw_text.splitlines()


def test_coordinate_indentation_resets_between_examples(tmp_path):
    path = make_pdf(tmp_path, [[(40, 100, "def f():"), (60, 116, "return 1"),
                               (60, 200, "def g():"), (80, 216, "return 2")]])
    assert pdf_service.read_structure(path, 1).clean_text == (
        "def f():\n    return 1\n\ndef g():\n    return 2"
    )


def test_preserves_inline_totals_beside_page_numbers(tmp_path):
    values = [542, 720, 381]
    path = make_pdf(tmp_path, [
        [(40, 750, f"Total    {value}"), (540, 750, str(n)), (260, 780, f"Page {n}")]
        for n, value in enumerate(values, 1)
    ])
    profile = pdf_service.get_pdf_info(path)["profile"]
    for n, value in enumerate(values, 1):
        page = pdf_service.read_structure(path, n, profile)
        assert page.clean_text == f"Total    {value}"


def test_preserves_prefix_values_and_removes_offset_folios(tmp_path):
    path = make_pdf(tmp_path, [
        [(40, 35, f"{value} | Samples"), (40, 770, f"Book | {n + 10}")]
        for n, value in enumerate([542, 720, 381], 1)
    ])
    assert pdf_service.get_pdf_page_text(path, 2) == "720 | Samples"


def test_preserves_paragraph_after_list(tmp_path):
    text = clean(tmp_path, "1. First\n2. Second\nA new paragraph.")
    assert text == "1. First\n2. Second\n\nA new paragraph."


def test_joins_indented_list_continuation(tmp_path):
    text = clean(tmp_path, "1. First\n    continues here.\n2. Second")
    assert text == "1. First continues here.\n2. Second"


def test_list_continuation_by_position(tmp_path):
    path = make_pdf(tmp_path, [[
        (40, 100, "- First"), (56, 114, "continued"), (40, 128, "- Second"),
        (40, 142, "new paragraph"), (40, 156, "continues."),
    ]])
    assert pdf_service.read_structure(path, 1).clean_text == (
        "- First continued\n- Second\n\nnew paragraph continues."
    )


@pytest.mark.parametrize("end_y,start_y,start_x", [
    (100, 680, 40), (100, 100, 40), (710, 680, 40), (710, 100, 260),
])
def test_does_not_link_distant_captions(tmp_path, end_y, start_y, start_x):
    path = make_pdf(tmp_path, [
        [(40, end_y, "This is an isolated caption")],
        [(start_x, start_y, "another isolated caption")],
    ])
    a, b = [pdf_service.read_structure(path, n) for n in (1, 2)]
    assert a.continues_to_next is None
    assert b.continues_from_previous is None


def test_detects_long_heading_on_sparse_page(tmp_path):
    blocks = classify(tmp_path, [(40, 100, "A large chapter title", 24, "helv"),
                                 (40, 125, "Body.")])
    assert [b.kind for b in blocks] == ["heading", "body"]


def test_small_footnote_does_not_turn_body_into_heading(tmp_path):
    blocks = classify(tmp_path, [(40, 100, "A normal opening sentence."),
                                 (40, 750, "Note", 8, "helv")])
    assert blocks[0].kind == "body"


@pytest.mark.parametrize("word", ["COVID-19", "10-20", "X-Ray"])
def test_preserves_hyphen_before_digits_and_capitals(tmp_path, word):
    left, right = word.split("-")
    left += "-"
    pages = linked(tmp_path, left, right)
    assert clean(tmp_path, left + "\n" + right) == word
    assert pdf_service.logical_paragraph(pages, 1, 0).text == word
    assert [page.clean_text for page in pages] == [left, right]


def test_preserves_spaced_dash_and_uppercase_page_start(tmp_path):
    assert clean(tmp_path, "A phrase -\nAnother phrase") == "A phrase - Another phrase"
    a, b = linked(tmp_path, "A phrase -", "Another phrase")
    assert a.continues_to_next is None and b.continues_from_previous is None


def test_preserves_proportional_font_code_block(tmp_path):
    code = "def price(x):\n    if x:\n        return x\n    return 0"
    text = clean(tmp_path, code + "\nThe next\nparagraph.")
    assert text == code + "\n\nThe next paragraph."


def test_code_indentation_survives_pdf_block_break(tmp_path):
    blocks = classify(tmp_path, [(40, 100, "def f(x):"), (40, 122, "    return x")])
    assert [b.kind for b in blocks] == ["code", "code"]
    assert blocks[1].clean_text == "    return x"


@pytest.mark.parametrize("labels", ["ABC", "123"])
def test_preserves_sequential_column_between_label_and_folio(tmp_path, labels):
    path = make_pdf(tmp_path, [
        [(40, 750, f"Sample {label}"), (300, 750, str(n + 50)), (540, 750, str(n))]
        for n, label in enumerate(labels, 1)
    ])
    profile = pdf_service.get_pdf_info(path)["profile"]
    assert pdf_service.read_structure(path, 2, profile).clean_text.split() == ["Sample", labels[1], "52"]


def test_preserves_table_values_beside_page_numbers(tmp_path):
    values = ["542", "720", "381"]
    path = make_pdf(tmp_path, [
        [(40, 750, f"Group {label}"), (300, 750, value), (540, 750, str(n))]
        for n, (label, value) in enumerate(zip("ABC", values), 1)
    ])
    profile = pdf_service.get_pdf_info(path)["profile"]
    for n, (label, value) in enumerate(zip("ABC", values), 1):
        page = pdf_service.read_structure(path, n, profile)
        assert page.clean_text.split() == ["Group", label, value]


def test_preserves_ambiguous_numbers_with_offset_pagination(tmp_path):
    path = make_pdf(tmp_path, [
        [(40, 770, str(value)), (530, 770, str(n + 50))]
        for n, value in enumerate([51, 65, 92, 54], 1)
    ])
    profile = pdf_service.get_pdf_info(path)["profile"]
    for n, value in enumerate([51, 65, 92, 54], 1):
        assert pdf_service.read_structure(path, n, profile).clean_text == str(value)


def book(tmp_path, count=6, alternating=False):
    pages = []
    for n in range(1, count + 1):
        header = "Even" if alternating and n % 2 == 0 else "Book"
        pages.append([(40, 35, header), (40, 140, "Repeated body"),
                      (40, 735, f"Note {n}: unique reference"),
                      (40, 780, "Publisher"), (530, 780, str(n))])
    path = make_pdf(tmp_path, pages)
    profile = pdf_service.get_pdf_info(path)["profile"]
    return pdf_service.read_structure(path, 1, profile)


def test_removes_repeated_headers(tmp_path):
    page = book(tmp_path)
    assert "Book" in page.raw_text and "Book" not in page.clean_text


def test_removes_repeated_footers(tmp_path):
    assert "Publisher" not in book(tmp_path).clean_text


def test_detects_changing_page_numbers(tmp_path):
    assert "1" not in book(tmp_path).clean_text.splitlines()


def test_handles_odd_even_headers(tmp_path):
    assert "Book" not in book(tmp_path, alternating=True).clean_text


def test_preserves_unique_footnotes(tmp_path):
    assert "Note 1: unique reference" in book(tmp_path).clean_text


def test_preserves_short_document_content(tmp_path):
    page = book(tmp_path, 2)
    assert "Book" in page.clean_text and "Publisher" in page.clean_text


def test_preserves_repeated_body_text(tmp_path):
    assert "Repeated body" in book(tmp_path).clean_text


def classify(tmp_path, rows):
    return pdf_service.read_structure(make_pdf(tmp_path, [rows]), 1).blocks


def test_detects_large_heading(tmp_path):
    blocks = classify(tmp_path, [(40, 100, "Chapter", 20, "hebo"), (40, 150, "Normal body text.")])
    assert [b.kind for b in blocks] == ["heading", "body"]


def test_preserves_heading_boundaries(tmp_path):
    blocks = classify(tmp_path, [(40, 100, "Title", 18, "helv"), (40, 119, "Body text follows here.")])
    assert blocks[0].kind == "heading" and blocks[0].clean_text == "Title"


def test_bold_body_is_not_always_heading(tmp_path):
    blocks = classify(tmp_path, [(40, 100, "A bold sentence.", 12, "hebo"), (40, 130, "More text.")])
    assert blocks[0].kind == "body"


def test_detects_code_block(tmp_path):
    assert classify(tmp_path, [(40, 100, "x = 1", 12, "cour")])[0].kind == "code"


def test_preserves_code_indentation(tmp_path):
    block = classify(tmp_path, [(40, 100, "def f():\n    return 2", 12, "cour")])[0]
    assert block.clean_text == "def f():\n    return 2"


def test_protects_table_like_layout(tmp_path):
    blocks = classify(tmp_path, [(40, 100, "Costs"), (310, 100, "Totals")])
    assert all(b.kind == "protected" for b in blocks)


def test_preserves_ambiguous_layout(tmp_path):
    blocks = classify(tmp_path, [(40, 100, "E = mc^2"), (40, 140, "A    B    C")])
    assert [b.kind for b in blocks] == ["protected", "protected"]


def clean(tmp_path, text, font="helv"):
    path = make_pdf(tmp_path, [[(40, 100, text, 12, font)]])
    return pdf_service.read_structure(path, 1).clean_text


def test_joins_wrapped_lines(tmp_path):
    assert clean(tmp_path, "Large language\nmodels learn.") == "Large language models learn."


def test_joins_high_confidence_split_words(tmp_path):
    assert clean(tmp_path, "under-\nstanding transla-\ntion") == "understanding translation"


def test_preserves_compound_hyphens(tmp_path):
    assert clean(tmp_path, "well-\nknown state-of-the-\nart") == "well-known state-of-the-art"


def test_preserves_ambiguous_hyphens(tmp_path):
    assert clean(tmp_path, "re-\ncreation") == "re-creation"


def test_preserves_paragraph_breaks(tmp_path):
    assert clean(tmp_path, "First paragraph.\n\nSecond paragraph.") == "First paragraph.\n\nSecond paragraph."


def test_preserves_list_items(tmp_path):
    assert clean(tmp_path, "1. First\n2. Second") == "1. First\n2. Second"


def test_preserves_code_lines(tmp_path):
    assert clean(tmp_path, "def f():\n    return 2", "cour") == "def f():\n    return 2"


def test_preserves_persian_zwnj():
    from services import pdf_cleanup
    assert pdf_cleanup.join_text("می‌خوانم", "و می‌نویسم") == "می‌خوانم و می‌نویسم"


def test_cleanup_is_idempotent(tmp_path):
    once = clean(tmp_path, "under-\nstanding the\nexample")
    assert clean(tmp_path, once) == once == "understanding the example"


def linked(tmp_path, *texts):
    pages = []
    heights = []
    for i, text in enumerate(texts):
        # A one-line middle page must span both the top and bottom margins.
        middle = 0 < i < len(texts) - 1
        heights.append(26 if middle else 800)
        baseline = 18 if middle else (100 if i else 710)
        pages.append([(40, baseline, text)] if text else [])
    path = make_pdf(tmp_path, pages, heights=heights)
    return [pdf_service.read_structure(path, i + 1) for i in range(len(pages))]


def test_links_continued_paragraph(tmp_path):
    a, b = linked(tmp_path, "A story about", "two people.")
    assert a.continues_to_next == (2, 0)
    assert b.continues_from_previous == (1, 0)


def test_reconstructs_cross_page_word(tmp_path):
    pages = linked(tmp_path, "An under-", "standing.")
    assert pdf_service.logical_paragraph(pages, 1, 0).text == "An understanding."


def test_preserves_physical_page_text(tmp_path):
    a, b = linked(tmp_path, "A story about", "two people.")
    assert pdf_service.logical_paragraph([b, a], 2, 0).text == "A story about two people."
    assert [a.clean_text, b.clean_text] == ["A story about", "two people."]


def test_does_not_link_new_heading(tmp_path):
    a, b = linked(tmp_path, "open ending", "Chapter Two")
    assert a.continues_to_next is None and b.continues_from_previous is None


def test_does_not_link_across_empty_page(tmp_path):
    a, b, c = linked(tmp_path, "open ending", "", "still open")
    assert a.continues_to_next is None and c.continues_from_previous is None


def test_handles_first_and_last_page(tmp_path):
    a, b = linked(tmp_path, "A story.", "another story")
    assert a.continues_from_previous is None and b.continues_to_next is None
    assert a.continues_to_next is None


def test_supports_multi_page_paragraph(tmp_path):
    pages = linked(tmp_path, "This is", "a long", "story.")
    paragraph = pdf_service.logical_paragraph(pages, 2, 0)
    assert paragraph.sources == [(1, 0), (2, 0), (3, 0)]
    assert paragraph.text == "This is a long story."


def test_no_duplicate_logical_content(tmp_path):
    pages = linked(tmp_path, "One", "two", "three.")
    assert pdf_service.logical_paragraph(pages, 3, 0).text == "One two three."


def test_preserves_numbered_titles_and_references(tmp_path):
    path = make_pdf(tmp_path, [
        [(30, 40, f"Chapter {i}"), (30, 740, f"See reference {i}"),
         (30, 780, f"Page {i}")] for i in range(1, 5)
    ])
    page = pdf_service.read_structure(path, 2, pdf_service.get_pdf_info(path)["profile"])
    assert page.clean_text == "Chapter 2\n\nSee reference 2"


def test_only_margins_is_not_a_scan(tmp_path):
    path = make_pdf(tmp_path, [[(30, 30, "Book")]] * 3)
    page = pdf_service.read_structure(path, 1, pdf_service.get_pdf_info(path)["profile"])
    assert page.has_text and page.clean_text == ""


def test_profile_reads_at_most_twenty_pages(tmp_path, monkeypatch):
    from services import pdf_structure

    path = make_pdf(tmp_path, [[(30, 30, "Book")]] * 101)
    seen = []
    extract = pdf_structure.extract

    def track(page):
        seen.append(page.number)
        return extract(page)

    monkeypatch.setattr(pdf_structure, "extract", track)
    pdf_service.get_pdf_info(path)
    assert len(set(seen)) == len(seen) == 20
    assert min(seen) == 0 and max(seen) == 100


def test_cross_page_join_stops_at_indented_paragraph(tmp_path):
    path = make_pdf(tmp_path, [
        [(40, 710, "A story about")],
        [(40, 100, "people."), (65, 116, "Another paragraph.")],
    ])
    pages = [pdf_service.read_structure(path, n) for n in (1, 2)]
    assert pdf_service.logical_paragraph(pages, 1, 0).text == "A story about people."


def test_hyphen_does_not_remove_compound_word(tmp_path):
    assert clean(tmp_path, "middle-\nage") == "middle-age"


def test_indented_lines_in_one_block_have_separate_sources():
    from services import pdf_cleanup
    from services.pdf_structure import PDFLine, PDFBlock, PDFPage

    lines = [
        PDFLine("people.", (40, 100, 100, 112), "Helvetica", 12, False, 2),
        PDFLine("Another paragraph.", (65, 116, 200, 128), "Helvetica", 12, False, 2),
    ]
    block = PDFBlock(lines)
    page = PDFPage(2, 600, 800, [block], block.raw_text)
    pdf_cleanup.classify(page)
    pdf_cleanup.clean_body(page)
    assert [b.clean_text for b in page.blocks] == ["people.", "Another paragraph."]
