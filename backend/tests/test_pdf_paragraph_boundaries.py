"""Exercise physical PDF extraction through to the paragraph reader."""
import fitz
import pytest

from pdf_fixtures import make_pdf
from services import pdf_cleanup, pdf_service
from services.pdf_structure import PDFBlock, PDFLine, PDFPage
from test_paragraphs import upload


@pytest.mark.parametrize("leading", [16, 20, 22, 24, 27])
def test_wrapped_sentence_and_orphan_are_one_reader_row(client, tmp_path, leading):
    text = ["We thought that we could hear the", "sound of someone running across the",
            "street.", "Another paragraph starts here."]
    path = make_pdf(tmp_path, [[(40, 80 + i * leading, t) for i, t in enumerate(text)]])
    key, doc = upload(client, path)
    expected = [" ".join(text[:3]), text[3]]
    url = f"/api/document/{key}/page/1"
    rows = client.get(url + "/paragraphs").json()["rows"]
    assert [r["source"] for r in rows] == expected
    assert client.get(url + "?text_only=true").json()["text"] == "\n\n".join(expected)
    assert [p.text for p in doc["paragraph_index"].page(1)] == expected


def test_continuation_across_independent_pdf_blocks(tmp_path):
    path = make_pdf(tmp_path, [[
        (56, 90, "The guide was written by"), (40, 112, "Mina."),
        (40, 158, "No."), (40, 180, "Yes."),
        (40, 225, "We gained an under-"), (40, 247, "standing."),
    ]])
    assert pdf_service.get_pdf_page_text(path, 1).split("\n\n") == [
        "The guide was written by Mina.", "No.", "Yes.", "We gained an understanding."]


def test_keep_indent_gap_title_and_list_boundaries(tmp_path):
    path = make_pdf(tmp_path, [[
        (40, 80, "Introduction", 18, "hebo"),
        (40, 108, "The first sentence runs"), (40, 128, "over two lines"),
        (64, 148, "Another paragraph with its"), (40, 168, "last word."),
        (40, 188, "1. Keep this"), (40, 208, "2. And this"),
        (40, 252, "An unfinished caption"), (40, 310, "different text."),
    ]])
    page = pdf_service.read_structure(path, 1)
    assert page.blocks[0].kind == "heading"
    assert page.clean_text.split("\n\n") == [
        "Introduction", "The first sentence runs over two lines",
        "Another paragraph with its last word.", "1. Keep this\n2. And this",
        "An unfinished caption", "different text."]


@pytest.mark.parametrize("grouped", [True, False])
def test_same_baseline_word_and_regular_line_continue(grouped):
    lines = [
        PDFLine("She worked", (40, 80, 110, 93), "Regular", 12, False, 1),
        PDFLine("alone", (116, 80, 147, 93), "Bold", 12, True, 1),
        PDFLine("until dawn.", (40, 101, 105, 114), "Regular", 12, False, 1),
    ]
    blocks = [PDFBlock(lines)] if grouped else [PDFBlock([line]) for line in lines]
    page = PDFPage(1, 600, 800, blocks, "")
    pdf_cleanup.classify(page)
    pdf_cleanup.clean_body(page)
    assert page.clean_text == "She worked alone until dawn."


def test_boundary_survives_page_join_and_real_paragraph(client, tmp_path):
    path = make_pdf(tmp_path, [
        [(40, 690, "They heard a strange"), (40, 712, "noise on the")],
        [(40, 90, "street."), (40, 112, "Nobody moved.")],
    ])
    key, doc = upload(client, path)
    index = doc["paragraph_index"]
    last, following = index.page(2)
    assert index.page(1) == (last,)
    assert last.text == "They heard a strange noise on the street."
    assert following.text == "Nobody moved."
    assert [s.page for s in last.sources] == [1, 2]
    first, second = [client.get(f"/api/document/{key}/page/{n}/paragraphs").json()["rows"]
                     for n in (1, 2)]
    assert first[0]["paragraph_id"] == second[0]["paragraph_id"]
    assert len(first[0]["boxes"]) == 2 and len(second[0]["boxes"]) == 1
    assert first[0]["boxes"][0][1] > .8
    assert second[0]["boxes"][0][1] < .15
    assert second[0]["boxes"][0][3] < second[1]["boxes"][0][1]


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_boxes_match_rendered_pdf(client, tmp_path, angle):
    path = make_pdf(tmp_path, [[(60, 160, "A line of text.")]])
    with fitz.open(path) as pdf:
        page = pdf[0]
        page.set_rotation(angle)
        rect = page.search_for("A line of text.")[0] * page.rotation_matrix
        expected = [rect.x0 / page.rect.width, rect.y0 / page.rect.height,
                    rect.x1 / page.rect.width, rect.y1 / page.rect.height]
        pdf.save(tmp_path / "turned.pdf")
    key, _ = upload(client, tmp_path / "turned.pdf")
    row, = client.get(f"/api/document/{key}/page/1/paragraphs").json()["rows"]
    assert row["boxes"][0] == pytest.approx(expected)


def test_abbreviation_and_emphasis_are_not_paragraphs(tmp_path):
    path = make_pdf(tmp_path, [[
        (40, 100, "The team invited Dr."), (40, 122, "Mina to describe the"),
        (40, 144, "process", 12, "hebo"), (40, 166, "in detail."),
        (40, 208, "Results", 12, "hebo"), (40, 230, "A new section."),
    ]])
    page = pdf_service.read_structure(path, 1)
    assert [(b.kind, b.clean_text) for b in page.blocks] == [
        ("body", "The team invited Dr. Mina to describe the process in detail."),
        ("heading", "Results"), ("body", "A new section.")]


def test_short_independent_answers_in_one_pdf_block(tmp_path):
    path = make_pdf(tmp_path, [[(40, 100, "No."), (40, 116, "Yes.")]])
    assert pdf_service.get_pdf_page_text(path, 1) == "No.\n\nYes."


@pytest.mark.parametrize("lines", [
    ["The", "next day he left."],
    ["A study of", "AI", "in schools."],
    ["Mina ran to", "the", "station."],
])
def test_standalone_word_in_prose_but_not_title(tmp_path, lines):
    rows = [(40, 100, "RESULTS"), (40, 122, "a summary.")]
    rows += [(40, 210 + 22 * i, text) for i, text in enumerate(lines)]
    path = make_pdf(tmp_path, [rows])
    assert pdf_service.get_pdf_page_text(path, 1).split("\n\n") == [
        "RESULTS", "a summary.", " ".join(lines)]
