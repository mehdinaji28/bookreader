"""docs/ideas/glossary, task 5: approved terms reach the model in every kind of translation."""
import json

import httpx
import pytest

from pdf_fixtures import draw_pdf, make_pdf, shaded_table
from services import ollama_service
from services.translation_repository import TranslationKey
from test_glossary import MODEL, add, change, insert, terms
from test_paragraph_api import page_revisions, rows, stream
from test_paragraphs import upload

PROSE = "Mirela Ashdown wrote the drift score on the board."
OTHER = "The lamp stayed on the table for the whole night."


@pytest.fixture
def book(client, tmp_path):
    key, doc = upload(client, make_pdf(tmp_path, [[(40, 100, PROSE), (40, 400, OTHER)]]))
    return f"/api/document/{key}", doc


@pytest.fixture
def model(mock_ollama):
    """`sent` holds the body of every request. `answers` are used once each, then the last one stays."""
    sent, answers = [], [{"response": "ترجمه.", "done": True, "done_reason": "stop"}]

    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": MODEL}]})
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": []})
        body = json.loads(request.content)
        sent.append(body)
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if callable(answer):
            answer = answer(body)
        return httpx.Response(200, text="\n".join(map(json.dumps, answer if isinstance(answer, list) else [answer])))

    mock_ollama(handler)
    return sent, answers


CUT = [{"response": "نیمهٔ اول "}, {"done": True, "done_reason": "length"}]
DONE = {"response": "پایان.", "done": True, "done_reason": "stop"}


def fields(body):
    return json.loads(body["prompt"].split("\n")[1])


def test_translation_sends_only_the_approved_terms_of_each_paragraph(client, book, model):
    url, doc = book
    add(client, url, "drift score", "امتیاز رانش")
    add(client, url, "lamp", "چراغ")
    add(client, url, "harbour", "بندر")
    add(client, url, "drift score", "Driftwert", language="de")
    insert(doc, "Mirela Ashdown", target="میرلا")  # still waits for the user
    insert(doc, "board", target="تخته", state="rejected")
    assert stream(client, url, page=1)[-1]["type"] == "done"
    assert [fields(b).get("glossary") for b in model[0]] == [{"drift score": "امتیاز رانش"}, {"lamp": "چراغ"}]


def test_translation_without_terms_sends_the_old_prompt(client, book, model):
    from services.paragraph_prompt import build_paragraph_prompt
    url, _ = book
    add(client, url, "harbour", "بندر")
    pid = rows(client, url)[1]["paragraph_id"]
    stream(client, url, paragraph_id=pid)
    body, = model[0]
    assert body["prompt"] == build_paragraph_prompt(OTHER, "fa")


def test_translation_uses_the_glossary_as_it_is_now(client, book, model):
    url, _ = book
    term = add(client, url, "lamp", "چراغ").json()
    pid = rows(client, url)[1]["paragraph_id"]
    stream(client, url, paragraph_id=pid)
    change(client, url, term, "save", target="فانوس")
    stream(client, url, paragraph_id=pid, action="restart", expected_revisions=page_revisions(client, url))
    assert [fields(b)["glossary"] for b in model[0]] == [{"lamp": "چراغ"}, {"lamp": "فانوس"}]


def test_translation_refine_keeps_the_terms(client, book, model):
    url, _ = book
    pid = rows(client, url)[1]["paragraph_id"]
    stream(client, url, paragraph_id=pid)
    path = f"{url}/paragraphs/{pid}/versions"

    def refine():
        revision = rows(client, url)[1]["revision"]
        assert client.post(path, json={"action": "refine", "revision": revision}).status_code == 200
        return model[0][-1]["prompt"]

    before = refine()
    assert "glossary" not in before.lower()
    add(client, url, "lamp", "چراغ")
    add(client, url, "drift score", "امتیاز رانش")
    after = refine()
    assert '{"lamp": "چراغ"}' in after and "امتیاز رانش" not in after


# ─── Stopping and going on ───────────────────────────────────

@pytest.fixture
def stopped(client, book, model):
    """The first paragraph has half a translation, made with one approved term."""
    url, _ = book
    term = add(client, url, "drift score", "امتیاز رانش").json()
    row = rows(client, url)[0]
    model[1][:] = [CUT, DONE]
    assert stream(client, url, paragraph_id=row["paragraph_id"])[-1]["type"] == "error"

    def resume():
        return stream(client, url, paragraph_id=row["paragraph_id"], action="resume",
                      expected_revisions=page_revisions(client, url))

    return url, term, resume


def test_translation_goes_on_with_the_same_terms(client, model, stopped):
    url, _, resume = stopped
    add(client, url, "lamp", "چراغ")  # not in this paragraph
    assert resume()[-1]["type"] == "done"
    assert fields(model[0][-1])["glossary"] == {"drift score": "امتیاز رانش"}
    assert fields(model[0][-1])["already_translated"] == "نیمهٔ اول "
    assert rows(client, url)[0]["text"] == "نیمهٔ اول پایان."


@pytest.mark.parametrize("edit", ["save", "reject", "new"])
def test_translation_does_not_mix_two_glossaries_in_one_paragraph(client, model, stopped, edit):
    url, term, resume = stopped
    if edit == "new":
        add(client, url, "Mirela Ashdown", "میرلا اشداون")
    else:
        change(client, url, term, edit, **({"target": "نمرهٔ رانش"} if edit == "save" else {}))
    event = resume()[-1]
    assert event["type"] == "error" and "از اول" in event["message"] and "واژه‌نامه" in event["message"]
    assert len(model[0]) == 1  # the model was not asked
    row = rows(client, url)[0]
    assert row["partial"] == "نیمهٔ اول " and not row["text"]
    events = stream(client, url, paragraph_id=row["paragraph_id"], action="restart",
                    expected_revisions=page_revisions(client, url))
    assert events[-1]["type"] == "done" and rows(client, url)[0]["text"] == "پایان."


@pytest.mark.parametrize("has_term", [False, True])
def test_translation_draft_from_before_the_glossary(client, book, model, has_term):
    """An old draft carries no terms: it goes on in a paragraph that still has none."""
    url, doc = book
    row = rows(client, url)[0]
    model[1][:] = [CUT, DONE]
    stream(client, url, paragraph_id=row["paragraph_id"])
    paragraph = doc["paragraph_index"].page(1)[0]
    attempt = doc["paragraphs"].repo.read(TranslationKey.for_paragraph(paragraph, "fa")).attempt
    assert set(attempt) == {"model", "prompt", "options"}
    if has_term:
        add(client, url, "drift score", "امتیاز رانش")
    events = stream(client, url, paragraph_id=row["paragraph_id"], action="resume",
                    expected_revisions=page_revisions(client, url))
    assert events[-1]["type"] == ("error" if has_term else "done")


def test_translation_of_a_book_deleted_meanwhile_saves_nothing(client, book, model):
    url, _ = book
    add(client, url, "lamp", "چراغ")
    model[1][:] = [lambda body: client.delete(url) and DONE]
    pid = rows(client, url)[1]["paragraph_id"]
    assert stream(client, url, paragraph_id=pid)[-1]["type"] in {"error", "stopped"}


# ─── Tables ──────────────────────────────────────────────────

def cells(body):
    return json.loads(body["prompt"].splitlines()[-1])


def answer(body, words=None):
    texts = {k: "متن ۲" if "2" in v else "متن" for k, v in cells(body).items()}
    return {"response": json.dumps(texts | (words or {})),
            "done": True, "done_reason": "stop"}


@pytest.fixture
def table(client, tmp_path):
    grid = [[["Category"], ["Old way"], ["New way"]],
            [["Drift score"], ["Needs skill"], ["Skill is", "optional"]],
            [["Dataset"], ["More about"], ["Phase 2 plan"]],
            [["Speed"], ["Useful"], ["Very useful"]]]
    key, doc = upload(client, draw_pdf(tmp_path, lambda page: shaded_table(page, rows=grid)))
    url = f"/api/document/{key}"
    row, = rows(client, url)
    assert row["block_kind"] == "table"
    return url, row["paragraph_id"]


def test_translation_of_a_table_gets_the_terms_of_its_cells(client, table, model):
    url, pid = table
    add(client, url, "drift score", "امتیاز رانش")
    add(client, url, "harbour", "بندر")
    add(client, url, "way New", "نباید بیاید")  # only across two cells
    model[1][:] = [answer]
    events = stream(client, url, paragraph_id=pid)
    assert events[-1]["type"] == "done", events[-1]
    prompt = model[0][0]["prompt"]
    assert '{"drift score": "امتیاز رانش"}' in prompt
    assert "بندر" not in prompt and "نباید بیاید" not in prompt


def test_translation_of_a_table_without_terms_sends_the_old_prompt(client, table, model):
    url, pid = table
    model[1][:] = [answer]
    stream(client, url, paragraph_id=pid)
    assert "glossary" not in model[0][0]["prompt"].lower() and len(model[0][0]["prompt"].splitlines()) == 2


def test_translation_of_a_table_sends_each_smaller_group_its_own_terms(client, table, model):
    url, pid = table
    add(client, url, "drift score", "امتیاز رانش")
    add(client, url, "speed", "سرعت")
    model[1][:] = [{"response": "{", "done": True, "done_reason": "length"}, answer]
    assert stream(client, url, paragraph_id=pid)[-1]["type"] == "done"
    whole, first, second = [b["prompt"] for b in model[0]]
    assert "امتیاز رانش" in whole and "سرعت" in whole
    assert "امتیاز رانش" in first and "سرعت" not in first
    assert "امتیاز رانش" not in second and "سرعت" in second


def test_translation_of_a_table_never_asks_for_another_number(client, table, model):
    """A cell must keep its numbers, so a translation that drops one would fail the table every time."""
    url, pid = table
    add(client, url, "Phase 2 plan", "برنامهٔ مرحلهٔ دوم")
    model[1][:] = [lambda body: answer(body, {"r2c2": "برنامهٔ مرحلهٔ ۲"})]
    assert stream(client, url, paragraph_id=pid)[-1]["type"] == "done"
    assert "مرحلهٔ دوم" not in model[0][0]["prompt"]
    model[1][:] = [lambda body: answer(body, {"r2c2": "برنامهٔ فاز ۲"})]
    term, = terms(client, url)
    change(client, url, term, "save", target="برنامهٔ فاز ۲")
    stream(client, url, paragraph_id=pid, action="restart", expected_revisions=page_revisions(client, url))
    assert "برنامهٔ فاز ۲" in model[0][-1]["prompt"]
