import pytest

from pdf_fixtures import draw_pdf, shaded_table
from services.markers import find_markers, restore_markers, without_trailing_marker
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
    ("Take vitamin C¹² daily.", "روزانه ویتامین C بخورید.", "روزانه ویتامین C بخورید.¹²"),
    ("Group A¹ was small.", "گروه A کوچک بود.", "گروه A کوچک بود.¹"),
    ("Phase 2² is over.", "فاز 2 تمام شد.", "فاز 2 تمام شد.²"),
    ("Plan A² is ready.", "طرح A آماده است.", "طرح A آماده است.²"),
    ("Cards⁷ ⁸ here.", "کارت⁷⁸ اینجا.", "کارت⁷ ⁸ اینجا."),
    ("Cards⁷ ⁸ here.", "کارت⁷ ⁸ اینجا.", "کارت⁷ ⁸ اینجا."),
    ("Cards⁷⁸ here.", "کارت⁷⁸ اینجا.", "کارت⁷⁸ اینجا."),
    ("Revenue² grew.", "درآمد 2 برابر شد.", "درآمد 2 برابر شد.²"),
    ("Use 26 cards.²⁶", "از 26 کارت [26]", "از 26 کارت²⁶"),
    ("See [26] here.²⁶", "اینجا [26] را ببینید.", "اینجا [26] را ببینید.²⁶"),
])
def test_restore_markers(source, text, expected):
    assert restore_markers(source, text) == expected


@pytest.mark.parametrize("text", ["مهارت [a]", "مهارت^a", "مهارت ^a^", "مهارتᵃ"])
@pytest.mark.parametrize("source", ["Skill is optionalᵃ", "This is a skillᵃ"])
def test_letter_marker_written_plainly_is_raised(source, text):
    assert restore_markers(source, text) == "مهارتᵃ"


@pytest.mark.parametrize("source", [
    "The gap is 10⁻⁹ m wide.", "It covers 25 mi² of land.", "Use 3 yd² of cloth.",
    "A 6 in² tile.", "The rate is 4 s⁻¹ here.", "It used the ¹⁴C method.", "The ¹³¹I dose.",
    "E = mc² holds.", "The area is πr² here.", "The R² value.", "It is 2¹⁰ bytes.", "The 5ᵗʰ group.",
    "It grows as O(n²).", "A² + B² = C²", "The cost is 2ⁿ steps.", "It is 5² here."])
def test_units_and_negative_powers_are_not_markers(source):
    assert find_markers(source) == []
    assert restore_markers(source, "ترجمه.") == "ترجمه."


@pytest.mark.parametrize("source,markers", [
    ("¹A note opens here.", ["¹"]), ("Table 3² and Figure 1ᵃ", ["²", "ᵃ"]), ("Costs 300¹ now.", ["¹"]),
    ("Cards⁷ + lists", ["⁷"]), ("Done. ¹In that year", ["¹"]),
    # The text alone cannot tell these apart. A lone small letter with ² reads as a power.
    ("The value x² is here.", [])])
def test_labels_after_a_letter_or_number(source, markers):
    assert find_markers(source) == markers


def test_marker_after_a_plain_word_in_is_kept():
    assert find_markers("The place we live in².") == ["²"]


def raised(page, x, y, parts):
    """Write one line whose (text, True) parts are raised labels."""
    for text, up in parts:
        x = run(page, x, y - 5 if up else y, text, 7 if up else 12)
    return x


def test_second_marker_stays_outside_the_next_word(client, tmp_path):
    def draw(page):
        x = raised(page, 50, 100, [("Paper cards", 0), ("7", 1), (" and wall lists", 0)])
        run(page, x + 4.5, 100, " were used by all of the groups.")
        run(page, 50, 300, "Another sentence is written lower on the same page.")
        run(page, x, 95, "8", 7)  # A link drawn after all of the text.

    assert sources(client, tmp_path, draw)[0].split() == (
        "Paper cards⁷ and wall lists⁸ were used by all of the groups.").split()


@pytest.mark.parametrize("parts,expected", [
    ([("It was found with the ", 0), ("14", 1), ("C method by them.", 0)],
     "It was found with the ¹⁴C method by them."),
    ([("a", 1), (" Mean of all runs. ", 0), ("b", 1), (" Only the first run.", 0)],
     "ᵃ Mean of all runs. ᵇ Only the first run."),
    ([("Paper cards", 0), ("7", 1), (" were used by all of them.", 0)],
     "Paper cards⁷ were used by all of them."),
])
def test_label_of_the_next_word_keeps_its_space(client, tmp_path, parts, expected):
    text, = sources(client, tmp_path, lambda page: raised(page, 50, 100, parts))
    assert " ".join(text.split()) == expected


@pytest.mark.parametrize("gap,expected", [(1.5, "⁷ ⁸"), (0, "⁷⁸")])
@pytest.mark.parametrize("detached", [False, True])
def test_adjacent_markers_stay_separate(client, tmp_path, gap, expected, detached):
    def draw(page):
        x = run(page, 50, 100, "Many small tools are still useful at work.")
        end = run(page, x, 95, "7", 7)
        if detached:
            run(page, 50, 300, "Another sentence is written lower on the same page.")
        run(page, end + gap, 95, "8", 7, "hebo")
        run(page, 50, 118, "The next sentence starts on a line of its own.")

    assert sources(client, tmp_path, draw)[0] == (
        f"Many small tools are still useful at work.{expected}")


def test_trailing_markers_are_ignored_together():
    assert without_trailing_marker("Done.⁷ ⁸ ") == "Done."


@pytest.mark.parametrize("detached", [False, True])
def test_inline_code_on_the_baseline_is_not_a_marker(client, tmp_path, detached):
    """The box of the small font ends higher than the box of the text, on one baseline."""
    def draw(page):
        x = run(page, 50, 100, "Set the value of ", 12, "cobo")
        end = run(page, x, 100, "k", 9)
        if detached:
            run(page, 50, 300, "Another sentence is on this page.", 12, "cobo")
        end = run(page, end, 100, " to ", 12, "cobo")
        end = run(page, end, 100, "5", 9)
        run(page, end, 100, " now.", 12, "cobo")

    # Text drawn after another sentence stays in its own block, as before.
    expected = ["Set the value of k", "to 5 now."] if detached else ["Set the value of k to 5 now."]
    found = [text.strip() for text in sources(client, tmp_path, draw)]
    assert [text for text in found if not text.startswith("Another")] == expected


def test_raised_label_beside_a_font_with_a_deep_box(client, tmp_path):
    def draw(page):
        x = run(page, 50, 100, "Small tools are useful.", 12, "cobo")
        run(page, x, 95.5, "7", 7)

    assert sources(client, tmp_path, draw) == ["Small tools are useful.⁷"]


@pytest.mark.parametrize("source,text,expected", [
    ("Carbon dioxide is rising fast.²", "CO2 به سرعت در حال افزایش است.", "CO2 به سرعت در حال افزایش است.²"),
    ("Hydrogen fuel² is clean.", "سوخت H2 پاک است.", "سوخت H2 پاک است.²"),
    ("The group two² is here.", "گروه2 اینجاست.", "گروه2 اینجاست.²"),
    ("The BERT² model works.", "مدل BERT2 کار می‌کند.", "مدل BERT² کار می‌کند."),
    ("Paper cards² work.", "کارت2 کار می‌کند.", "کارت² کار می‌کند."),
])
def test_real_digit_is_not_raised(source, text, expected):
    assert restore_markers(source, text) == expected


def test_number_above_a_title_stays_apart(tmp_path):
    import fitz
    from services import pdf_markers, pdf_structure
    wrong = []
    for title in ("Planning the project", "Small tools for reading", "The first paper", "How people make lists"):
        for size in (20, 24, 28):
            for label in (10, 12, 14):
                for lift in (14, 18, 22, 25, 28, 32):
                    with fitz.open() as pdf:
                        page = pdf.new_page(width=600, height=800)
                        run(page, 300 - fitz.get_text_length(title, fontsize=size) / 2, 200, title, size)
                        run(page, 300 - fitz.get_text_length("3", fontsize=label) / 2, 200 - lift, "3", label)
                        result = pdf_structure.extract(page)
                        pdf_markers.attach_markers(page, result)
                    texts = [line.text.strip() for block in result.blocks for line in block.lines]
                    if sorted(texts) != sorted([title, "3"]):
                        wrong.append((title, size, label, lift, texts))
    assert wrong == []
