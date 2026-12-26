import json

import fitz
import pytest

from pdf_fixtures import SHADE, draw_pdf, make_pdf, random_table, shaded_table, tight_table
from services.paragraph_prompt import select_context
from services.progress import translation_progress
from test_paragraphs import upload
from test_paragraph_api import fake, rows, stream, page_revisions


def grid(tmp_path, *, ruled=True, merged=False, multiline=False):
    path = tmp_path / "grid.pdf"
    with fitz.open() as pdf:
        page = pdf.new_page(width=600, height=800)
        page.insert_text((50, 60), "Table 1. Product data.")
        if ruled:
            for i in range(5):
                page.draw_line((50, 100 + 36 * i), (500, 100 + 36 * i))
            for j in range(4):
                start = 136 if merged and j == 1 else 100
                page.draw_line((50 + 150 * j, start), (50 + 150 * j, 244))
        for i in range(4):
            for j in range(3):
                if merged and (i, j) == (0, 1):
                    continue
                page.insert_text((55 + 150 * j, 115 + 36 * i), f"Item {i}{j}", fontsize=12)
        if multiline:
            page.insert_text((55, 166), "second line", fontsize=12)
        page.insert_text((50, 290), "A separate sentence follows.")
        pdf.save(path)
    return path


@pytest.mark.parametrize("ruled", [True, False])
def test_table_is_one_translation_unit(client, tmp_path, ruled, mock_ollama, monkeypatch):
    from test_stream import TAGS
    monkeypatch.setitem(TAGS, "models", [*TAGS["models"], {"name": "chosen"}])
    key, doc = upload(client, grid(tmp_path, ruled=ruled))
    url = f"/api/document/{key}"
    before, row, after = client.get(url + "/page/1/paragraphs").json()["rows"]
    assert before["source"] == "Table 1. Product data."
    assert after["source"] == "A separate sentence follows."
    assert row["block_kind"] == "table" and len(row["boxes"]) == 1
    assert row["cells"] == [[f"Item {i}{j}" for j in range(3)] for i in range(4)]
    index = doc["paragraph_index"]
    a, table, b = index.page(1)
    assert select_context(a, (None, table)) == select_context(b, (table, None)) == ("", "")
    assert translation_progress(index, doc["paragraphs"].repo, "fa")[:2] == (0, 3)
    values = {f"r{i}c{j}": f"مورد {i}{j}" for i in reversed(range(4)) for j in range(3)}
    seen = fake(mock_ollama, {"response": json.dumps(values), "done": True})
    for _ in range(2):
        events = stream(client, url, paragraph_id=table.paragraph_id, model="chosen")
        assert events[-1]["type"] == "done"
        assert events[-2]["entry"]["translated_cells"][1][2] == "مورد 12"
    payload, = [json.loads(r.content) for r in seen if r.url.path == "/api/generate"]
    assert payload["model"] == "chosen"
    assert set(payload["format"]["required"]) == set(values)
    assert translation_progress(index, doc["paragraphs"].repo, "fa")[:2] == (1, 3)


@pytest.mark.parametrize("merged,ruled", [(True, True), (False, False), (False, True)])
def test_multiline_and_merged_cells(client, tmp_path, merged, ruled, mock_ollama):
    key, _ = upload(client, grid(tmp_path, ruled=ruled, merged=merged, multiline=True))
    _, row, _ = client.get(f"/api/document/{key}/page/1/paragraphs").json()["rows"]
    assert row["block_kind"] == "table"
    assert row["source"].count("second line") == 1
    assert row["translatable"]
    assert row["cells"][1][0].splitlines() == ["Item 10", "second line"]
    assert row["estimated_grid"] == (not ruled)
    if merged:
        assert row["spans"] == {"r0c0": [1, 2], "r0c1": [0, 0]}
    values = {f"r{i}c{j}": f"مورد {i}{j}" for i in range(4) for j in range(3)
              if not (merged and (i, j) == (0, 1))}
    values["r1c0"] += "\nخط دوم"
    fake(mock_ollama, {"response": json.dumps(values), "done": True})
    events = stream(client, f"/api/document/{key}", paragraph_id=row["paragraph_id"])
    assert events[-1]["type"] == "done"
    result = rows(client, f"/api/document/{key}")[1]
    assert result["translated_cells"][1][0] == "مورد 10\nخط دوم"
    assert result["translated_cells"][0][2] == "مورد 02"
    if merged:
        assert result["translated_cells"][0][1] == ""


def test_two_prose_columns_are_not_a_table(client, tmp_path):
    lines = [(x, y, "This is a full line of narrative text.")
             for y in range(100, 200, 18) for x in (40, 310)]
    key, _ = upload(client, make_pdf(tmp_path, [lines]))
    rows = client.get(f"/api/document/{key}/page/1/paragraphs").json()["rows"]
    assert all(row["block_kind"] != "table" for row in rows)


def test_vertical_merge_keeps_following_column(client, tmp_path):
    path = tmp_path / "vertical.pdf"
    with fitz.open() as pdf:
        page = pdf.new_page()
        for x in (50, 200, 350):
            page.draw_line((x, 100), (x, 208))
        for y in (100, 136, 172, 208):
            page.draw_line((200 if y == 172 else 50, y), (350, y))
        for x, y, value in [(55, 120, "Group"), (205, 120, "Size"), (55, 156, "Sample"),
                            (205, 156, "Small"), (205, 192, "Large")]:
            page.insert_text((x, y), value)
        pdf.save(path)
    key, _ = upload(client, path)
    row, = rows(client, f"/api/document/{key}")
    assert row["spans"] == {"r1c0": [2, 1], "r2c0": [0, 0]}
    assert row["cells"][2] == ["", "Large"]


@pytest.mark.parametrize("note", ["Table 1. Overall results.", "A separate sentence follows."])
def test_borderless_final_row(client, tmp_path, mock_ollama, note):
    grid = [["Test", "Count", "Rate"], ["Alpha", "14", "92%"],
            ["Beta", "16", "98%"], ["Total", "", "95%"]]
    lines = [(40 + 130 * j, y, cell) for y, row in zip([120, 147, 174, 202], grid)
             for j, cell in enumerate(row) if cell]
    key, _ = upload(client, make_pdf(tmp_path, [lines + [(40, 229, note)]]))
    url = f"/api/document/{key}"
    result = rows(client, url)
    assert result[0]["cells"] == grid
    table, after = result
    assert after["source"] == note
    assert 202 / 800 < table["boxes"][0][3] < after["boxes"][0][1]
    values = {"r0c0": "آزمون", "r0c1": "تعداد", "r0c2": "نرخ",
              "r1c0": "آلفا", "r2c0": "بتا", "r3c0": "جمع"}
    fake(mock_ollama, {"response": json.dumps(values), "done": True})
    events = stream(client, url, paragraph_id=table["paragraph_id"])
    assert events[-1]["type"] == "done"
    assert rows(client, url)[0]["translated_cells"][-1] == ["جمع", "", "95%"]


def test_incomplete_borderless_row_preserves_gap(client, tmp_path):
    path = make_pdf(tmp_path, [[(40 + j * 130, 100 + i * 27, f"Value {i}{j}")
                                for i in range(4) for j in range(3) if (i, j) != (2, 1)]])
    key, _ = upload(client, path)
    row, = rows(client, f"/api/document/{key}")
    assert row["estimated_grid"] and row["translatable"]
    assert row["cells"][2] == ["Value 20", "", "Value 22"]


def test_recover_text_when_grid_extraction_is_lossy(client, tmp_path, monkeypatch):
    path = grid(tmp_path)
    with fitz.open(path) as pdf:
        table_type = type(pdf[0].find_tables().tables[0])
    monkeypatch.setattr(table_type, "extract", lambda self: [["Incomplete"]])
    key, _ = upload(client, path)
    _, row, _ = rows(client, f"/api/document/{key}")
    assert row["estimated_grid"] and row["translatable"]
    assert row["cells"] == [[f"Item {i}{j}" for j in range(3)] for i in range(4)]


def test_small_borderless_table_with_numeric_data(client, tmp_path):
    path = make_pdf(tmp_path, [[(40, 100, "Model"), (240, 100, "Accuracy"),
                               (40, 122, "Baseline"), (240, 122, "92%")]])
    key, _ = upload(client, path)
    row, = client.get(f"/api/document/{key}/page/1/paragraphs").json()["rows"]
    assert row["cells"] == [["Model", "Accuracy"], ["Baseline", "92%"]]


def test_page_translation_retains_quantities_and_previous_table(client, tmp_path, mock_ollama):
    path = make_pdf(tmp_path, [[(40, 100, "Model"), (200, 100, "Size"), (360, 100, "Accuracy"),
                               (40, 122, "Small"), (200, 122, "7B"), (360, 122, "92%")]])
    key, _ = upload(client, path)
    url = f"/api/document/{key}"
    values = {"r0c0": "مدل", "r0c1": "اندازه", "r0c2": "دقت", "r1c0": "کوچک"}
    seen = fake(mock_ollama, {"response": json.dumps(values), "done": True})
    assert stream(client, url, page=1)[-1]["type"] == "done"
    payload, = [json.loads(r.content) for r in seen if r.url.path == "/api/generate"]
    assert "7B" not in payload["prompt"] and "92%" not in payload["prompt"]
    row, = rows(client, url)
    assert row["translated_cells"] == [["مدل", "اندازه", "دقت"], ["کوچک", "7B", "92%"]]
    assert row["cells"][1][0] == "Small"
    fake(mock_ollama, {"response": "{}", "done": True})
    assert stream(client, url, page=1, action="restart",
                  expected_revisions=page_revisions(client, url))[-1]["type"] == "error"
    assert rows(client, url)[0]["translated_cells"] == row["translated_cells"]


@pytest.mark.parametrize("response", [
    '{}', '{"r0c0":"x","r0c1":"y"}', '{"r0c0":"x 12","r0c0":"x 12"}',
    '{"r0c0":"x 13"}', '{"r0c0":null}', '{"r0c0":""}', 'not json',
])
def test_reject_invalid_cell_translations(response):
    from services.table_translation import validate_cells
    from services.ollama_service import OllamaError
    with pytest.raises(OllamaError):
        validate_cells(response, {"r0c0": "Item 12"})


@pytest.mark.parametrize("source,result", [("Item 12", "12"), ("Accuracy", "---")])
def test_text_cell_must_retain_words(source, result):
    from services.table_translation import validate_cells, CellError
    with pytest.raises(CellError):
        validate_cells(json.dumps({"r0c0": result}), {"r0c0": source})
    valid = {"r0c0": "AI", "r0c1": "۱۲٪"}
    assert validate_cells(json.dumps(valid), {"r0c0": "AI", "r0c1": "12%"}) == {
        "r0c0": "AI", "r0c1": "12%"}


def test_symbols_only_retry_does_not_count_as_progress(client, tmp_path, mock_ollama):
    path = make_pdf(tmp_path, [[(40, 100, "Model"), (240, 100, "Accuracy"),
                               (40, 122, "Baseline"), (240, 122, "92%")]])
    key, doc = upload(client, path)
    seen = fake(mock_ollama, {"response": json.dumps({k: "---" for k in ("r0c0", "r0c1", "r1c0")}),
                              "done": True})
    events = stream(client, f"/api/document/{key}", page=1)
    assert events[-1]["type"] == "error"
    assert len([r for r in seen if r.url.path == "/api/generate"]) == 2
    assert translation_progress(doc["paragraph_index"], doc["translations"], "fa") == (0, 1, 0)


@pytest.mark.parametrize("localized", ["۱۲٫۵٪", "١٢٫٥ ٪", "12.5 %"])
def test_equivalent_number_formats_keep_original(localized):
    from services.table_translation import validate_cells
    raw = json.dumps({"r0c0": "رشد " + localized})
    assert validate_cells(raw, {"r0c0": "Growth 12.5%"}) == {"r0c0": "رشد 12.5%"}


@pytest.mark.parametrize("source,result", [
    ("5 mg", "5 kg"), ("Storage 32 GB", "حافظه 32 MB"),
    ("Speed 100 km/h", "سرعت 100"), ("Storage 32 GB", "32 GB"),
    ("Values 5 mg and 10 kg", "مقادیر ۵ kg و ۱۰ mg"),
    ("Rate 10 ppm", "نرخ ۱۰ rpm"),
    ("Rate 10 ppm", "نرخ ۱۰"),
    ("Rates 10 ppm and 20 rpm", "نرخ‌ها ۱۰ rpm و ۲۰ ppm"),
])
def test_reject_changed_units(source, result):
    from services.table_translation import validate_cells, CellError
    with pytest.raises(CellError):
        validate_cells(json.dumps({"r0c0": result}), {"r0c0": source})


def test_rate_units_are_local_but_ordinary_words_can_be_translated():
    from services.paragraphs import text_cells
    from services.table_translation import validate_cells
    grid = [["10 ppm", "20rpm", "10 ppb", "20 RPM", "Rate 10 ppm", "10 samples"]]
    source = dict(text_cells(grid))
    assert source == {"r0c4": "Rate 10 ppm", "r0c5": "10 samples"}
    raw = json.dumps({"r0c4": "نرخ ۱۰ ppm", "r0c5": "۱۰ نمونه"})
    assert validate_cells(raw, source) == {"r0c4": "نرخ 10 ppm", "r0c5": "10 نمونه"}


def test_units_stay_local_and_allow_localized_digits():
    from services.paragraphs import text_cells
    from services.table_translation import validate_cells
    grid = [["5 mg", "100 km/h", "32GB", "Storage 32 GB at 50%"]]
    source = dict(text_cells(grid))
    assert source == {"r0c3": grid[0][-1]}
    raw = json.dumps({"r0c3": "حافظه ۳۲GB در ۵۰٪"})
    assert validate_cells(raw, source) == {"r0c3": "حافظه 32 GB در 50%"}


@pytest.mark.parametrize("localized", ["−٫۵٪", "-۰٫۵٪"])
def test_leading_decimal_preserves_sign_and_sentence_period(localized):
    from services.table_translation import validate_cells, CellError
    source = {"r0c0": "Growth -.5%."}
    raw = json.dumps({"r0c0": f"رشد {localized}."})
    assert validate_cells(raw, source) == {"r0c0": "رشد -.5%."}
    for wrong in ("5%", "-5%", ".5%"):
        with pytest.raises(CellError):
            validate_cells(json.dumps({"r0c0": "رشد " + wrong}), source)


@pytest.mark.parametrize("label,quantity,translated,wrong", [
    ("Growth", ".5%", "رشد", "5%"),
    ("Dose", ".5 mg", "مقدار", "5 mg"),
    ("Rate", "10 ppm", "نرخ", "10 rpm"),
    ("Rate", "10 ppm", "نرخ", "10"),
    ("Rates", "10 ppm / 20 rpm", "نرخ‌ها", "10 rpm / 20 ppm"),
])
def test_quantity_repair_preserves_versions_and_progress(
        client, tmp_path, monkeypatch, label, quantity, translated, wrong):
    from services import ollama_service
    path = make_pdf(tmp_path, [[(40, 100, "Item"), (240, 100, "Count"),
                               (40, 122, f"{label} {quantity}"), (240, 122, "12")]])
    key, doc = upload(client, path)
    url = f"/api/document/{key}"
    calls = []

    async def resolve(model):
        return "selected"

    async def generate(text, language, model, *, usage, background, table_keys, glossary, subject):
        calls.append(json.loads(text))
        usage.finish({"done_reason": "stop"})
        if "r1c0" in table_keys:
            yield json.dumps({"r0c0": "مورد", "r0c1": "تعداد", "r1c0": f"{translated} {wrong}"})
        else:
            yield json.dumps({"r1c0s0": repair})

    monkeypatch.setattr(ollama_service, "_resolve_model", resolve)
    monkeypatch.setattr(ollama_service, "stream_translate", generate)
    for repair, status, count in [("---", "error", 0), (translated, "done", 1),
                                  (f"{translated} {wrong}", "error", 1)]:
        calls.clear()
        events = stream(client, url, page=1, action="restart", expected_revisions=page_revisions(client, url))
        assert events[-1]["type"] == status
        assert len(calls) == 2 and calls[1] == {"r1c0s0": label}
        cells = rows(client, url)[0]["translated_cells"]
        if count:
            assert cells[1][0] == f"{translated} {quantity}"
        else:
            assert cells is None
        assert translation_progress(doc["paragraph_index"], doc["translations"], "fa")[:2] == (count, 1)


@pytest.mark.parametrize("quantity,wrong", [("12", "13"), ("32 GB", "32 MB")])
def test_repair_only_invalid_cells_with_numbers_locked(client, tmp_path, monkeypatch, quantity, wrong):
    from services import ollama_service
    path = make_pdf(tmp_path, [[(40, 100, "Model"), (240, 100, "Accuracy"),
                               (40, 122, "Group " + quantity), (240, 122, "92%")]])
    key, _ = upload(client, path)
    calls = []

    async def resolve(model):
        return "selected"

    async def generate(text, language, model, *, usage, background, table_keys, glossary, subject):
        calls.append(json.loads(text))
        usage.finish({"done_reason": "stop"})
        if len(calls) == 1:
            yield json.dumps({"r0c0": "مدل", "r1c0": "گروه " + wrong})
        else:
            yield json.dumps({"r0c1": "دقت", "r1c0s0": "گروه"})

    monkeypatch.setattr(ollama_service, "_resolve_model", resolve)
    monkeypatch.setattr(ollama_service, "stream_translate", generate)
    events = stream(client, f"/api/document/{key}", page=1)
    assert calls == [{"r0c0": "Model", "r0c1": "Accuracy", "r1c0": "Group " + quantity},
                     {"r0c1": "Accuracy", "r1c0s0": "Group"}]
    assert events[-1]["type"] == "done"
    assert events[-2]["entry"]["translated_cells"] == [["مدل", "دقت"], ["گروه " + quantity, "92%"]]


def test_persistent_empty_cell_identifies_position(client, tmp_path, mock_ollama):
    path = make_pdf(tmp_path, [[(40, 100, "Model"), (240, 100, "Accuracy"),
                               (40, 122, "Baseline"), (240, 122, "92%")]])
    key, _ = upload(client, path)
    url = f"/api/document/{key}"
    seen = fake(mock_ollama, {"response": "{}", "done": True})
    events = stream(client, url, page=1)
    assert events[-1]["type"] == "error"
    assert "سطر 1، ستون 1" in events[-1]["message"]
    assert len([r for r in seen if r.url.path == "/api/generate"]) == 2
    assert rows(client, url)[0]["translated_cells"] is None


def test_output_limit_retries_groups_as_one_table(client, tmp_path, monkeypatch):
    from services import ollama_service
    path = make_pdf(tmp_path, [[(40, 100, "Model"), (240, 100, "Accuracy"),
                               (40, 122, "Baseline"), (240, 122, "92%")]])
    key, _ = upload(client, path)
    calls = []

    async def resolve(model):
        return "selected"

    async def generate(text, language, model, *, usage, background, table_keys, glossary, subject):
        calls.append(table_keys)
        usage.finish({"done_reason": "length" if len(calls) == 1 else "stop"})
        yield '{"partial":' if len(calls) == 1 else json.dumps(
            {k: "translated " + value for k, value in json.loads(text).items()})

    monkeypatch.setattr(ollama_service, "_resolve_model", resolve)
    monkeypatch.setattr(ollama_service, "stream_translate", generate)
    events = stream(client, f"/api/document/{key}", page=1)
    assert [event["type"] for event in events] == ["job", "start", "paragraph_done", "done"]
    assert calls == [["r0c0", "r0c1", "r1c0"], ["r0c0"], ["r0c1", "r1c0"]]
    assert events[-2]["entry"]["translated_cells"][1] == ["translated Baseline", "92%"]


FULL = [["Category", "Old way", "New way"],
        ["Modeling\nand training", "Needs skill\nto train\na model", "Skill is\noptional"],
        ["Dataset", "More about\nfeatures", "Less about\nfeatures"],
        ["Speed\ntuning", "Useful", "Very useful"]]


def page_rows(client, tmp_path, draw):
    key, _ = upload(client, draw_pdf(tmp_path, draw))
    return rows(client, f"/api/document/{key}")


def test_shaded_table_keeps_white_rows(client, tmp_path):
    row, = page_rows(client, tmp_path, shaded_table)
    assert row["block_kind"] == "table"
    assert row["cells"] == FULL
    assert row["spans"] == {} and row["estimated_grid"] is False


def test_header_only_shading_finds_rows(client, tmp_path):
    body = [[[f"Item {r}{c}"] for c in range(3)] for r in range(4)]
    body[2][1].append("second line")
    row, = page_rows(client, tmp_path, lambda page: shaded_table(page, rows=body, shade={0}))
    assert row["cells"] == [["\n".join(cell) for cell in line] for line in body]
    assert row["estimated_grid"] is True


def test_white_header_above_shaded_rows(client, tmp_path):
    row, = page_rows(client, tmp_path, lambda page: shaded_table(page, shade={1, 3}))
    assert row["cells"] == FULL


def test_shaded_row_span(client, tmp_path):
    body = [[[""], ["Model A"], ["Model B"]],
            [["Score", "overall"], ["90%", "best"], ["79%", "best"]],
            [[], ["83%", "plain"], ["71%", "plain"]]]
    row, = page_rows(client, tmp_path, lambda page: shaded_table(page, rows=body, skip={(2, 0)}))
    assert row["cells"] == [["", "Model A", "Model B"],
                            ["Score\noverall", "90%\nbest", "79%\nbest"],
                            ["", "83%\nplain", "71%\nplain"]]
    assert row["spans"] == {"r1c0": [2, 1], "r2c0": [0, 0]}


def test_unshaded_label_column_is_not_a_span(client, tmp_path):
    row, = page_rows(client, tmp_path, lambda page: shaded_table(page, skip={(2, 0)}))
    assert row["cells"] == FULL and row["spans"] == {}


def test_shaded_column_span(client, tmp_path):
    def draw(page):
        shaded_table(page, rows=[[["Name"], ["Results"], []], [["One"], ["Low"], ["High"]],
                                 [["Two"], ["Mid"], ["Top"]]], skip={(0, 1), (0, 2)})
        page.draw_rect((180, 100, 540, 140), color=None, fill=SHADE)
        page.insert_text((187, 124), "Results", fontname="hebo", fontsize=12)

    row, = page_rows(client, tmp_path, draw)
    assert [len(line) for line in row["cells"]] == [3, 3, 3]
    assert row["cells"][1:] == [["One", "Low", "High"], ["Two", "Mid", "Top"]]
    assert row["spans"] == {"r0c1": [1, 2], "r0c2": [0, 0]}


def test_shaded_table_clipped_at_edge(client, tmp_path):
    xs = (50, 200, 350, 500, 700, 900)
    body = [[[f"Cell {r}{c}"] for c in range(5)] for r in range(3)]
    row, = page_rows(client, tmp_path, lambda page: shaded_table(page, rows=body, xs=xs))
    assert [line[:4] for line in row["cells"]] == [[f"Cell {r}{c}" for c in range(4)] for r in range(3)]
    assert all(0 <= edge <= 1 for edge in row["boxes"][0])


def test_callout_is_not_a_table(client, tmp_path):
    def draw(page):
        page.draw_rect((50, 100, 540, 200), color=None, fill=SHADE)
        for i in range(3):
            page.insert_text((60, 125 + 20 * i), f"Line {i} of a note that explains the idea in full.", fontsize=12)
        page.insert_text((50, 240), "The page continues with ordinary text below it.", fontsize=12)

    assert all(row["block_kind"] != "table" for row in page_rows(client, tmp_path, draw))


@pytest.mark.parametrize("between", ["", "A sentence between both tables that crosses every column edge."])
def test_two_shaded_tables_stay_apart(client, tmp_path, between):
    def draw(page):
        end = shaded_table(page)
        if between:
            page.insert_text((50, end + 30), between, fontsize=12)
        shaded_table(page, end + 60)

    tables = [row for row in page_rows(client, tmp_path, draw) if row["block_kind"] == "table"]
    assert [row["cells"] for row in tables] == [FULL, FULL]


def test_caption_and_note_stay_outside_table(client, tmp_path):
    def draw(page):
        page.insert_text((50, 80), "Table 1. How the work has changed", fontsize=9)
        page.insert_text((50, 92), "over time.", fontsize=9)
        end = shaded_table(page)
        page.insert_text((60, end + 30), "Many people would dispute this claim about the work.", fontsize=9)

    caption, table, note = page_rows(client, tmp_path, draw)
    assert caption["source"].startswith("Table 1.") and note["source"].startswith("Many people")
    assert caption["translatable"] and note["translatable"]
    assert table["cells"] == FULL
    assert table["boxes"][0][1] == pytest.approx(100 / 800, abs=.002)


def test_ruled_table_with_shading_uses_its_rules(client, tmp_path):
    def draw(page):
        end = shaded_table(page)
        for x in (50, 180, 330, 540):
            page.draw_line((x, 100), (x, end))
        for y in (100, 140, 220, 280, end):
            page.draw_line((50, y), (540, y))

    row, = page_rows(client, tmp_path, draw)
    assert row["cells"] == FULL


def test_blank_line_inside_a_white_cell(client, tmp_path):
    def draw(page):
        for top, bottom in ((100, 140), (280, 330)):
            for left, right in ((50, 300), (300, 540)):
                page.draw_rect((left, top, right, bottom), color=None, fill=SHADE)
        for x, y, value in ((60, 124, "Name"), (310, 124, "Example"), (60, 164, "First"),
                            (310, 164, "input text"), (310, 264, "output text"),
                            (60, 304, "Second"), (310, 304, "more text")):
            page.insert_text((x, y), value, fontsize=12)

    row, = page_rows(client, tmp_path, draw)
    assert row["cells"] == [["Name", "Example"], ["First", "input text\noutput text"], ["Second", "more text"]]


def test_highlighted_code_is_not_a_table(client, tmp_path):
    def draw(page):
        for i, words in enumerate((["alpha"], ["beta", "gamma"], ["delta"], ["omega"])):
            for j, word in enumerate(words):
                x, y = 60 + 120 * j, 100 + 20 * i
                page.draw_rect((x, y, x + 120, y + 20), color=None, fill=SHADE)
                page.insert_text((x + 4, y + 15), word, fontsize=12, fontname="cour")

    assert all(row["block_kind"] != "table" for row in page_rows(client, tmp_path, draw))


ITEMS = [[f"Item {r}{c}" for c in range(3)] for r in range(6)]


@pytest.mark.parametrize("rules", [(), (0, 1, 2, 3, 4)])
def test_white_rows_between_bands_stay_apart(client, tmp_path, rules):
    row, = page_rows(client, tmp_path, lambda page: tight_table(page, ITEMS, shade={0, 5}, rules=rules))
    assert row["cells"] == ITEMS and row["spans"] == {}


@pytest.mark.parametrize("step", [16, 40])
def test_white_rows_after_two_band_header(client, tmp_path, step):
    def draw(page):
        tight_table(page, ITEMS[:2], shade={0, 1})
        tight_table(page, ITEMS[2:], step, top=132)
        page.insert_text((50, 340), "The page goes on with a sentence that is not part of the table.", fontsize=10)

    row, after = page_rows(client, tmp_path, draw)
    assert row["cells"] == ITEMS
    assert after["block_kind"] != "table"


def test_white_rows_above_the_first_band(client, tmp_path):
    row, = page_rows(client, tmp_path, lambda page: tight_table(page, ITEMS, shade={2, 4}, rules=(0,)))
    assert row["cells"] == ITEMS


def test_wrapped_white_rows_split_only_between_rows(client, tmp_path):
    """Two white rows in a run: lines of one cell stay together, a sparse cell stays empty."""
    def draw(page):
        tight_table(page, [ITEMS[0]], 24, shade={0})
        for y, texts in ((139, ("One", "first line", "short")), (151, ("", "second line", "")),
                         (173, ("Two", "third line", "")), (185, ("more", "fourth line", ""))):
            for x, text in zip((56, 206, 356), texts):
                page.insert_text((x, y), text, fontsize=10)
        tight_table(page, [ITEMS[5]], 24, shade={0}, top=196)

    row, = page_rows(client, tmp_path, draw)
    assert row["cells"] == [ITEMS[0], ["One", "first line\nsecond line", "short"],
                            ["Two\nmore", "third line\nfourth line", ""], ITEMS[5]]


def test_equal_wrapped_cells_stay_one_row(client, tmp_path):
    body = [[["Name"], ["Old"], ["New"]], [["First", "label"], ["one", "two"], ["three", "four"]],
            [["Last"], ["five"], ["six"]]]
    row, = page_rows(client, tmp_path, lambda page: shaded_table(page, rows=body))
    assert row["cells"][1] == ["First\nlabel", "one\ntwo", "three\nfour"]


def test_tight_uncoloured_labels_stay_in_their_rows(client, tmp_path):
    row, = page_rows(client, tmp_path, lambda page: tight_table(
        page, ITEMS[:5], shade={0, 2, 4}, skip={(2, 0), (4, 0)}))
    assert row["cells"] == ITEMS[:5] and row["spans"] == {}


@pytest.mark.parametrize("marker", [False, True])
def test_ruled_spans_survive_a_marker(client, tmp_path, marker):
    def draw(page):
        for y in (100, 130, 160, 190):
            page.draw_line((50, y), (500, y))
        for x, top in ((50, 100), (200, 100), (350, 130), (500, 100)):
            page.draw_line((x, top), (x, 190))
        page.insert_text((56, 118), "Name", fontsize=12)
        page.insert_text((206, 118), "Results of both runs", fontsize=12)
        for y, label in ((148, "One"), (178, "Two")):
            for x, text in ((56, label), (206, "Low"), (356, "High")):
                page.insert_text((x, y), text, fontsize=12)
        if marker:
            page.insert_text((356 + fitz.get_text_length("High", fontsize=12), 142), "7", fontsize=7)

    row, = page_rows(client, tmp_path, draw)
    assert row["spans"] == {"r0c1": [1, 2], "r0c2": [0, 0]} and row["estimated_grid"] is False
    assert [[cell or "" for cell in line] for line in row["cells"]] == [
        ["Name", "Results of both runs", ""],
        ["One", "Low", "High⁷" if marker else "High"], ["Two", "Low", "High"]]


@pytest.mark.parametrize("height", [9.5, 12])
def test_short_ruled_rows_are_a_table(client, tmp_path, height):
    def draw(page):
        xs = (50, 200, 350, 500)
        for r in range(5):
            y = 100 + height * r
            for left, right in zip(xs, xs[1:]):
                page.draw_rect((left, y, right, y + height), color=(0, 0, 0))
            page.insert_text((56, y + height - 2.5), f"Row {r}", fontsize=7)
        page.insert_text((206, 100 + height - 2.5), "Second", fontsize=7)

    row, = page_rows(client, tmp_path, draw)
    assert row["block_kind"] == "table"
    assert [[cell or "" for cell in line] for line in row["cells"]] == [
        ["Row 0", "Second", ""], *([f"Row {r}", "", ""] for r in range(1, 5))]


def test_marker_does_not_hide_a_removed_cell():
    from services.table_translation import validate_cells, CellError
    with pytest.raises(CellError):
        validate_cells(json.dumps({"r0c0": "—"}), {"r0c0": "Totalᵃ"})
    assert validate_cells(json.dumps({"r0c0": "جمع"}), {"r0c0": "Totalᵃ"}) == {"r0c0": "جمعᵃ"}


def test_repair_keeps_a_lone_marker_out_of_the_request():
    from services.table_translation import _repair_inputs
    fragments, templates = _repair_inputs({"r0c0": "Score 90%ᵃ"})
    assert fragments == {"r0c0s0": "Score"}
    assert "".join(p if isinstance(p, str) else p[0] + "امتیاز" + p[2]
                   for p in templates["r0c0"]) == "امتیاز 90%ᵃ"


@pytest.mark.parametrize("rules", [(), (3,)])
def test_inset_text_below_white_rows_is_not_a_row(client, tmp_path, rules):
    def draw(page):
        end = tight_table(page, ITEMS[:4], shade={0, 1}, rules=rules)
        page.insert_text((60, end + 30), "See the notes below.", fontsize=10)

    table, note = page_rows(client, tmp_path, draw)
    assert table["cells"] == ITEMS[:4]
    assert note["source"] == "See the notes below."


def test_highlight_inside_the_last_white_cell_stays_in_the_table(client, tmp_path):
    lines = ["first line", "second line", "marked code", "last line"]

    def draw(page):
        end = tight_table(page, ITEMS[:2], 24, shade={0, 1})
        page.insert_text((56, end + 16), "Label", fontsize=10)
        for left, right in ((206, 246), (246, 300)):  # Two highlighted words of one code line.
            page.draw_rect((left, end + 36, right, end + 50), color=None, fill=SHADE)
        for i, text in enumerate(lines):
            page.insert_text((206, end + 16 + 15 * i), text, fontsize=10)
        page.insert_text((356, end + 16), "Value", fontsize=10)

    row, = page_rows(client, tmp_path, draw)
    assert row["cells"] == [*ITEMS[:2], ["Label", "\n".join(lines), "Value"]]


LONG = [[f"Item {r}{c}" for c in range(3)] for r in range(8)]


@pytest.mark.parametrize("count", [3, 5])
def test_three_line_cells_stay_one_row(client, tmp_path, count):
    body = [[["Name"], ["Old"], ["New"]],
            [[f"Cell {c}{i}" for i in range(count)] for c in range(3)],
            [["Last"], ["five"], ["six"]]]
    row, = page_rows(client, tmp_path, lambda page: shaded_table(page, rows=body))
    assert row["cells"] == [["\n".join(cell) for cell in line] for line in body]


@pytest.mark.parametrize("step", [16, 20])
@pytest.mark.parametrize("group", [2, 4])
def test_one_box_behind_two_rows(client, tmp_path, step, group):
    def draw(page):
        for first in range(0, 8, 2 * group):
            for left, right in ((50, 200), (200, 350), (350, 500)):
                page.draw_rect((left, 100 + step * first, right, 100 + step * (first + group)),
                               color=None, fill=SHADE)
        tight_table(page, LONG, step)

    row, = page_rows(client, tmp_path, draw)
    assert row["cells"] == LONG and row["spans"] == {}


def test_single_rule_does_not_join_rows(client, tmp_path):
    row, = page_rows(client, tmp_path, lambda page: tight_table(page, LONG, shade={0, 7}, rules=(4,)))
    assert row["cells"] == LONG


@pytest.mark.parametrize("ruled", [True, False])
def test_header_only_wrapped_rows_follow_rules(client, tmp_path, ruled):
    def draw(page):
        tight_table(page, [["Name", "Old", "New"]], 20, shade={0})
        for r in range(3):
            for x, name in ((56, "Label"), (206, "Left"), (356, "Right")):
                for i, word in enumerate(("first", "second")):
                    page.insert_text((x, 132 + 30 * r + 12 * i), f"{name} {r} {word}", fontsize=10)
            if ruled:
                page.draw_line((50, 150 + 30 * r), (500, 150 + 30 * r))

    row, = page_rows(client, tmp_path, draw)
    assert row["cells"] == [["Name", "Old", "New"]] + [
        [f"{name} {r} first\n{name} {r} second" for name in ("Label", "Left", "Right")] for r in range(3)]


def test_header_only_single_wrapped_row(client, tmp_path):
    def draw(page):
        tight_table(page, [["Name", "Old", "New"]], 24, shade={0})
        for i, words in enumerate((("Small tools", "Many people", "Some groups"), ("that are", "still use", "have made"),
                                   ("easy to use", "paper cards", "their own"))):
            for x, text in zip((56, 206, 356), words):
                page.insert_text((x, 139 + 12 * i), text, fontsize=10)

    row, = page_rows(client, tmp_path, draw)
    assert row["cells"][1:] == [["Small tools\nthat are\neasy to use", "Many people\nstill use\npaper cards",
                                 "Some groups\nhave made\ntheir own"]]
    assert row["estimated_grid"] is True


def test_tall_header_above_tight_white_rows(client, tmp_path):
    def draw(page):
        tight_table(page, LONG[:1], 28, shade={0})
        tight_table(page, LONG[1:7], 16, top=128)
        tight_table(page, LONG[7:], 28, shade={0}, top=224)

    row, = page_rows(client, tmp_path, draw)
    assert row["cells"] == LONG


def test_row_with_empty_first_cell(client, tmp_path):
    body = [["Team", "Role", "Colour"], ["Ann", "Lead", "Red"], ["", "Dev", "Blue"], ["", "Ops", "Green"],
            ["Total", "three", "all"]]
    row, = page_rows(client, tmp_path, lambda page: tight_table(page, body, 20, shade={0, 4}))
    assert row["cells"] == body


@pytest.mark.parametrize("step", [16, 24])
def test_section_title_row_keeps_one_table(client, tmp_path, step):
    title = "All of the people who joined the group later"
    body = [*LONG[:3], [title, "", ""], *LONG[4:7]]
    row, = page_rows(client, tmp_path, lambda page: tight_table(page, body, step, shade={0, 2, 4, 6}))
    assert row["cells"] == body
    assert row["spans"] == {"r3c0": [1, 3], "r3c1": [0, 0], "r3c2": [0, 0]}


@pytest.mark.parametrize("gap", [0, 2, 4])
def test_marker_beside_the_next_ruled_cell(client, tmp_path, gap):
    def draw(page):
        for y in (100, 120, 140):
            page.draw_line((50, y), (170, y))
        for x in (50, 110, 170):
            page.draw_line((x, 100), (x, 140))
        width = fitz.get_text_length("Header", fontsize=11)
        x = 109 - gap - width
        page.insert_text((x, 114), "Header", fontsize=11)
        page.insert_text((x + width, 109), "a", fontsize=6)
        for at, text in (((112, 114), "Total"), ((60, 134), "One"), ((113, 134), "Two")):
            page.insert_text(at, text, fontsize=11)

    row, = page_rows(client, tmp_path, draw)
    assert row["cells"] == [["Headerᵃ", "Total"], ["One", "Two"]] and row["estimated_grid"] is False


@pytest.mark.parametrize("source,answer,saved", [
    ("Revenue²", "درآمد 2", "درآمد²"), ("Sales²", "فروش (2)", "فروش²"), ("Revenue²", "درآمد ۲", "درآمد²"),
    ("Skillᵃ", "مهارت (a)", "مهارتᵃ")])
def test_cell_marker_written_as_a_digit(source, answer, saved):
    from services.table_translation import validate_cells
    assert validate_cells(json.dumps({"r0c0": answer}), {"r0c0": source}) == {"r0c0": saved}


def test_real_number_in_a_marked_cell_is_still_checked():
    from services.table_translation import validate_cells, CellError
    with pytest.raises(CellError):
        validate_cells(json.dumps({"r0c0": "درآمد 3"}), {"r0c0": "Revenue²"})
    assert validate_cells(json.dumps({"r0c0": "مرحلهٔ 2"}), {"r0c0": "Phase 2²"}) == {"r0c0": "مرحلهٔ 2²"}


def test_white_header_above_the_only_band(client, tmp_path):
    row, = page_rows(client, tmp_path, lambda page: tight_table(page, LONG[:3], 20, shade={1}))
    assert row["cells"] == LONG[:3]


def test_label_only_row_below_a_tall_header(client, tmp_path):
    body = [["Name", "Value"], ["One", "first"], ["Two", ""], ["Three", "third"], ["Four", "fourth"]]

    def draw(page):
        tight_table(page, body[:1], 30, shade={0}, xs=(50, 280, 500))
        tight_table(page, body[1:], 18, top=130, xs=(50, 280, 500))

    row, = page_rows(client, tmp_path, draw)
    assert row["cells"] == body


def test_narrow_number_columns_stay_apart(client, tmp_path):
    body = [["Name", "2019", "2020", "2021"], ["Alpha", "1234", "2345", "3456"], ["Beta", "1111", "2222", "3333"]]
    xs = (50, 110, 137, 164, 191)

    def draw(page):
        for r, row in enumerate(body):
            y = 100 + 18 * r
            for c, text in enumerate(row):
                page.draw_rect((xs[c], y, xs[c + 1], y + 18), color=None, fill=SHADE)
                x = xs[c + 1] - 2 - fitz.get_text_length(text, fontsize=10) if c else xs[0] + 6
                page.insert_text((x, y + 13), text, fontsize=10)

    row, = page_rows(client, tmp_path, draw)
    assert row["cells"] == body and row["estimated_grid"] is False


def test_row_box_behind_cell_boxes(client, tmp_path):
    body = [["Name", "Old", "New"], ["Alpha", "one", "two"], ["Beta", "three", "four"],
            ["Gamma", "five", "six"], ["Total", "seven", "eight"]]

    def draw(page):
        for r in (0, 2, 4):
            page.draw_rect((50, 100 + 20 * r, 500, 120 + 20 * r), color=None, fill=SHADE)
        tight_table(page, body, 20, shade={0, 2, 4})

    row, = page_rows(client, tmp_path, draw)
    assert row["cells"] == body and row["spans"] == {}


def test_merged_cell_in_a_coloured_table(client, tmp_path):
    body = [["Kind", "Name", "Colour"], ["", "Apple", "Red"], ["", "Pear", "Green"],
            ["Leaf", "Mint", "Dark"], ["Root", "Beet", "Purple"]]

    def draw(page):
        page.draw_rect((50, 120, 200, 160), color=None, fill=SHADE)
        tight_table(page, body, 20, shade=range(5), skip={(1, 0), (2, 0)})
        page.insert_text((56, 144), "Fruit", fontsize=10)

    row, = page_rows(client, tmp_path, draw)
    assert row["spans"] == {"r1c0": [2, 1], "r2c0": [0, 0]}
    assert [[cell or "" for cell in line] for line in row["cells"]] == [
        body[0], ["Fruit", "Apple", "Red"], *body[2:]]


def test_merged_cell_beside_wrapped_cells(client, tmp_path):
    def draw(page):
        edges = (100, 120, 152, 184)
        for top, bottom in zip(edges, edges[1:]):
            for left, right in ((200, 350), (350, 500)):
                page.draw_rect((left, top, right, bottom), color=None, fill=SHADE)
        for top, bottom in ((100, 120), (120, 184)):
            page.draw_rect((50, top, 200, bottom), color=None, fill=SHADE)
        for x, y, text in ((56, 114, "Kind"), (206, 114, "Name"), (356, 114, "Use"), (56, 156, "Fruit"),
                           (206, 133, "Apple"), (206, 145, "small"), (356, 133, "Cakes"), (356, 145, "pies"),
                           (206, 165, "Pear"), (206, 177, "sweet"), (356, 165, "Juice"), (356, 177, "jam")):
            page.insert_text((x, y), text, fontsize=10)

    row, = page_rows(client, tmp_path, draw)
    assert row["spans"] == {"r1c0": [2, 1], "r2c0": [0, 0]}
    assert [[cell or "" for cell in line] for line in row["cells"]] == [
        ["Kind", "Name", "Use"], ["Fruit", "Apple\nsmall", "Cakes\npies"], ["", "Pear\nsweet", "Juice\njam"]]


@pytest.mark.parametrize("white", [False, True])
def test_sparse_rows_below_a_coloured_header(client, tmp_path, white):
    body = [["Name", "Speed", "Notes"], ["Alpha", "10", "good"], ["", "", "see below"],
            ["Beta", "20", "fine"], ["", "7", ""], ["Gamma", "5", "ok"]]

    def draw(page):
        if white:
            for r in range(1, 6):
                for left, right in ((50, 200), (200, 350), (350, 500)):
                    page.draw_rect((left, 100 + 22 * r, right, 122 + 22 * r), color=None, fill=(1, 1, 1))
        tight_table(page, body, 22, shade={0})

    row, = page_rows(client, tmp_path, draw)
    assert row["cells"] == body


@pytest.mark.parametrize("white", [False, True])
def test_wrapped_line_below_a_coloured_header_stays_in_its_cell(client, tmp_path, white):
    def draw(page):
        tops = (100, 122, 156, 178)
        if white:
            for top, bottom in zip(tops[1:], (*tops[2:], 200)):
                for left, right in ((50, 200), (200, 350), (350, 500)):
                    page.draw_rect((left, top, right, bottom), color=None, fill=(1, 1, 1))
        tight_table(page, [["Name", "Speed", "Notes"]], 22, shade={0})
        for y, texts in ((137, ("Alpha", "10", "a longer")), (149, ("", "", "remark")),
                         (171, ("Beta", "20", "fine")), (193, ("Gamma", "5", "ok"))):
            for x, text in zip((56, 206, 356), texts):
                page.insert_text((x, y), text, fontsize=10)

    row, = page_rows(client, tmp_path, draw)
    assert row["cells"] == [["Name", "Speed", "Notes"], ["Alpha", "10", "a longer\nremark"],
                            ["Beta", "20", "fine"], ["Gamma", "5", "ok"]]


@pytest.mark.parametrize("source,answer,saved", [
    ("Phase one¹", "فاز 1", "فاز 1¹"), ("Group two²", "گروه ۲", "گروه ۲²"), ("The first run¹", "اجرای 1", "اجرای 1¹"),
    ("Part II²", "بخش 2", "بخش 2²"), ("Two groups of 50¹", "2 گروه 50", "2 گروه 50¹")])
def test_number_word_in_a_marked_cell(source, answer, saved):
    from services.table_translation import validate_cells
    assert validate_cells(json.dumps({"r0c0": answer}), {"r0c0": source}) == {"r0c0": saved}


@pytest.mark.parametrize("source,answer", [("Phase one", "فاز 2"), ("Phase one", "فاز 1 و 1"), ("Two groups of 5", "2 گروه"),
                                           ("What I need", "1 چیزی که لازم دارم"),
                                           ("Metres per second", "2 متر بر ثانیه")])
def test_number_word_does_not_allow_another_number(source, answer):
    from services.table_translation import validate_cells, CellError
    with pytest.raises(CellError):
        validate_cells(json.dumps({"r0c0": answer}), {"r0c0": source})


def coloured(page, *boxes):
    for box in boxes:
        page.draw_rect(box, color=None, fill=SHADE)


def table_of(result):
    """The table with the most rows and the text of everything outside it."""
    table = max((row for row in result if row["block_kind"] == "table"), key=lambda row: len(row["cells"]))
    return table["cells"], [row["source"].strip() for row in result if row is not table]


def test_header_boxes_wider_than_the_columns(client, tmp_path):
    body = [[f"C{c} {r}" for c in range(4)] for r in range(1, 5)]

    def draw(page):
        coloured(page, (50, 100, 290, 122), (290, 100, 530, 122))
        page.insert_text((56, 115), "Before", fontsize=10)
        page.insert_text((296, 115), "After", fontsize=10)
        tight_table(page, body, 22, top=122, xs=(50, 170, 290, 410, 530))

    cells, others = table_of(page_rows(client, tmp_path, draw))
    assert cells[-4:] == body
    assert "Before" in " ".join(others + cells[0]) and "After" in " ".join(others + cells[0])


@pytest.mark.parametrize("sales", ["Sales", "Sales of paper and small cards"])
def test_uncoloured_corner_keeps_row_labels(client, tmp_path, sales):
    body = [["", "2023", "2024"], [sales, "10", "20"], ["Costs", "30", "40"], ["Total", "50", "60"]]
    cells, others = table_of(page_rows(client, tmp_path, lambda page: tight_table(
        page, body, 22, shade={0}, skip={(0, 0)})))
    assert cells[-3:] == body[1:]
    assert not {sales, "Costs", "Total"} & set(others)


def test_two_tier_coloured_header(client, tmp_path):
    body = [[str(2020 + r), f"{r}1", f"{r}2"] for r in range(4)]

    def draw(page):
        coloured(page, (50, 100, 200, 144), (200, 100, 500, 122), (200, 122, 350, 144), (350, 122, 500, 144))
        for x, y, text in ((56, 126, "Year"), (206, 115, "Sales"), (206, 137, "North"), (356, 137, "South")):
            page.insert_text((x, y), text, fontsize=10)
        tight_table(page, body, 22, top=144)

    cells, others = table_of(page_rows(client, tmp_path, draw))
    assert cells[-4:] == body
    assert not {"2020", "2021", "2022", "2023"} & set(others)


def test_text_beside_a_coloured_table_does_not_break_it(client, tmp_path):
    def draw(page):
        tight_table(page, ITEMS, 16, shade={0, 2, 4}, xs=(50, 130, 210, 290))
        for i in range(8):
            page.insert_text((320, 104 + 13 * i), "Ordinary words of the other column go on.", fontsize=10)

    assert [row["cells"] for row in page_rows(client, tmp_path, draw) if row["block_kind"] == "table"] == [ITEMS]


def test_bullets_in_a_cell_do_not_break_a_table(client, tmp_path):
    body = [["Name", "Old", "New"], ["Alpha", "one", "two"], ["Beta", "three", "four"], ["Gamma", "five", "six"]]

    def draw(page):
        tight_table(page, [[row[0], "", row[2]] for row in body], 20, shade={0, 2})
        for r, row in enumerate(body):
            if r:
                page.draw_circle((210, 110 + 20 * r), 1.5, color=None, fill=(0, 0, 0))
                page.insert_text((206, 114 + 20 * r), "-", fontsize=10)
            page.insert_text((224 if r else 206, 114 + 20 * r), row[1], fontsize=10)

    row, = page_rows(client, tmp_path, draw)
    assert [[line[0], line[1].replace("-", "").strip(), line[2]] for line in row["cells"]] == body


def test_random_shaded_tables(tmp_path):
    """Many combinations of colours, spacing and wrapped cells, each with a known answer."""
    from services import pdf_structure, pdf_tables
    wrong = []
    for seed in range(120):
        draw, expected = random_table(seed)
        with fitz.open(draw_pdf(tmp_path, draw)) as pdf:
            page = pdf_structure.extract(pdf[0])
            pdf_tables.group_tables(pdf[0], page)
        if [block.cells for block in page.blocks] != [expected]:
            wrong.append(seed)
    assert wrong == []
