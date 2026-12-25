import pytest

from pdf_fixtures import draw_pdf, shaded_table
from services.markers import restore_markers
from test_paragraph_api import rows
from test_paragraphs import upload


def sources(client, tmp_path, draw):
    key, _ = upload(client, draw_pdf(tmp_path, draw))
    return [row["source"] for row in rows(client, f"/api/document/{key}")]


def run(page, x, y, text, size=12, font="helv"):
    """Write text and return where it ends."""
    import fitz
    page.insert_text((x, y), text, fontsize=size, fontname=font)
    return x + fitz.get_text_length(text, fontname=font, fontsize=size)


def test_marker_joins_word(client, tmp_path):
    def draw(page):
        run(page, 50, 100, "The first paragraph has enough words to be ordinary prose on this page.")
        x = run(page, 50, 140, "Small tools can still be useful to many people at work.")
        run(page, x, 134, "26", 8, "hebo")
        run(page, 50, 180, "Another paragraph starts here and it is not part of the one above.")

    assert sources(client, tmp_path, draw)[1:] == [
        "Small tools can still be useful to many people at work.²⁶",
        "Another paragraph starts here and it is not part of the one above."]


@pytest.mark.parametrize("last", [False, True])
def test_marker_inside_sentence_keeps_paragraph(client, tmp_path, last):
    def draw(page):
        x = run(page, 50, 100, "The first group used paper cards")
        if not last:
            end = run(page, x, 93, "7", 8)
        run(page, x + 5, 100, " while the second group kept")
        run(page, 50, 118, "a simple list on the wall of the reading room.")
        if last:  # some PDF writers emit every raised link at the end of the page
            run(page, x, 93, "7", 8)

    assert sources(client, tmp_path, draw) == [
        "The first group used paper cards⁷ while the second group kept "
        "a simple list on the wall of the reading room."]


def test_two_markers_inside_one_line(client, tmp_path):
    def draw(page):
        first = run(page, 50, 100, "Paper cards")
        second = run(page, first + 6, 100, "and wall lists")
        run(page, second + 6, 100, "were used by all of the groups.")
        run(page, first, 93, "7", 8)
        run(page, second, 93, "8", 8)

    assert sources(client, tmp_path, draw) == [
        "Paper cards⁷ and wall lists⁸ were used by all of the groups."]


def test_note_label_of_the_same_size(client, tmp_path):
    def draw(page):
        run(page, 50, 100, "The first paragraph has enough words to be ordinary prose on this page.")
        run(page, 50, 700, "26", 9, "hebo")
        run(page, 64, 704.5, "This note explains the claim in a few plain words.", 9)

    assert sources(client, tmp_path, draw)[1:] == ["²⁶ This note explains the claim in a few plain words."]


def test_marker_in_table_cell(client, tmp_path):
    def draw(page):
        shaded_table(page)
        import fitz
        page.insert_text((337 + fitz.get_text_length("optional", fontsize=12), 178), "a", fontsize=8)
        page.insert_text((60, 360), "a", fontsize=8)
        page.insert_text((70, 366), "Some readers disagree with this short remark.", fontsize=9)

    key, _ = upload(client, draw_pdf(tmp_path, draw))
    table, note = rows(client, f"/api/document/{key}")
    assert table["cells"][1][2] == "Skill is\noptionalᵃ"
    assert note["source"] == "ᵃ Some readers disagree with this short remark."


def test_plain_numbers_stay(client, tmp_path):
    def draw(page):
        run(page, 50, 100, "In 2019 the club had 26 members and 3 rooms for its many readers.")
        run(page, 50, 140, "1. The first item of a list stays exactly as it was written.")
        run(page, 50, 180, "42")

    assert sources(client, tmp_path, draw) == [
        "In 2019 the club had 26 members and 3 rooms for its many readers.",
        "1. The first item of a list stays exactly as it was written.", "42"]


@pytest.mark.parametrize("source,text,expected", [
    ("Done.²⁶", "انجام شد.²⁶", "انجام شد.²⁶"),
    ("Done.²⁶", "انجام شد.", "انجام شد.²⁶"),
    ("Done.²⁶", "انجام شد.26", "انجام شد.²⁶"),
    ("Done.²⁶", "انجام شد. [۲۶]", "انجام شد.²⁶"),
    ("In 26 days.²⁶", "در 26 روز.", "در 26 روز.²⁶"),
    ("Cards⁷ and lists⁸.", "کارت⁷ و فهرست.", "کارت⁷ و فهرست.⁸"),
    ("Cards⁷ and lists⁸.", "کارت و فهرست.", "کارت و فهرست.⁷ ⁸"),
    ("Twenty-six people came.²⁶", "تعداد 26 نفر آمدند.", "تعداد 26 نفر آمدند.²⁶"),
    ("One and a half⁵ hours.", "حدود 1.5 ساعت.", "حدود 1.5 ساعت.⁵"),
    ("Use 25 m² or 10⁹ or x² here.", "اینجا یک میلیارد.", "اینجا یک میلیارد."),
    ("No marker.", "بدون شماره 26.", "بدون شماره 26."),
])
def test_restore_markers(source, text, expected):
    assert restore_markers(source, text) == expected
