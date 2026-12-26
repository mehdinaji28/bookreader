"""docs/ideas/glossary: names and terms of a book keep the translation the user approved."""
import asyncio
import json
from pathlib import Path
import random
import threading
import time

import httpx
import pytest

import main
from conftest import TEST_DOCS
from services import ollama_service
from services.translation_repository import TranslationKey, Version
from pdf_fixtures import draw_pdf, make_pdf, shaded_table
from test_document_storage import query
from test_paragraph_api import setup_book
from test_paragraphs import upload


def terms(client, url, language="fa"):
    response = client.get(url + "/terms", params={"target_lang": language})
    assert response.status_code == 200, response.text
    return response.json()["terms"]


def add(client, url, source, target="معادل", language="fa"):
    return client.post(url + "/terms", json={"source": source, "target": target, "target_lang": language})


def change(client, url, term, action, **more):
    return client.post(f"{url}/terms/{term['id']}", json={"action": action, "revision": term["revision"], **more})


def insert(doc, source, *, language="fa", target="", state="candidate", origin="found", count=3):
    """A row as a scan leaves it."""
    from db.models import Term
    from services.glossary import term_key
    with main.app.state.db.session(write=True) as session:
        row = Term(book_id=doc["book_id"], target_language=language, source=source, key=term_key(source),
                   target=target, state=state, origin=origin, count=count, first_page=1,
                   example=f"About {source}.", revision=1)
        session.add(row)
        session.flush()
        return row.id


def old_storage(db):
    """A registered book in a database of an earlier version. The models may already
    have columns that its tables do not have."""
    from sqlalchemy import text
    from db.documents import DocumentStore
    with db.session(write=True) as session:
        session.execute(text("insert into books (id, fingerprint, name, format) values (1, 'abc', 'a.pdf', 'pdf')"))
        session.execute(text("insert into structures (id, book_id, structure_version, total_pages) values (1, 1, 1, 1)"))
        session.execute(text("insert into uploads (doc_id, book_id, extension) values ('copy', 1, '.pdf')"))
    return DocumentStore(db, 1, 1)


# ─── Task 1: table and API ───────────────────────────────────

def test_store_added_term_is_approved_and_survives_a_restart(client, tmp_path):
    url, doc = setup_book(client, tmp_path)
    added = add(client, url, "  drift \n score ", " امتیاز  رانش ")
    assert added.status_code == 200, added.text
    term = added.json()
    assert (term["source"], term["target"], term["state"], term["origin"]) == (
        "drift score", "امتیاز رانش", "approved", "manual")
    assert term["count"] is None and term["example"] is None and term["revision"] == 1

    main.app.state.db.close()  # a new connection, as after a restart
    main.app.state.db.start()
    _, again = upload(client, Path(doc["path"]), "renamed.pdf")
    second = next(f"/api/document/{key}" for key, value in main.documents.items() if value is again)
    assert terms(client, second) == [term]


def test_store_each_language_and_book_has_its_own_list(client, tmp_path):
    url, _ = setup_book(client, tmp_path)
    other, _ = upload(client, TEST_DOCS / "sample.docx")
    assert add(client, url, "Accord", "آکورد").is_success
    assert add(client, url, "Accord", "Akkord", "de").is_success
    assert [t["target"] for t in terms(client, url)] == ["آکورد"]
    assert [t["target"] for t in terms(client, url, "de")] == ["Akkord"]
    assert terms(client, f"/api/document/{other}") == []
    assert client.get(url + "/terms", params={"target_lang": "xx"}).status_code == 422
    assert add(client, url, "Accord", "x", "xx").status_code == 422
    assert client.get("/api/document/unknown/terms").status_code == 404


def test_store_duplicate_names_the_existing_term(client, tmp_path):
    url, doc = setup_book(client, tmp_path)
    existing = insert(doc, "Reader’s Guide", state="rejected")
    for source in ("Reader's Guide", "reader’s  guide", "READER'S GUIDE"):
        response = add(client, url, source, "راهنما")
        assert response.status_code == 409
        assert response.json()["detail"] == "این اصطلاح از قبل در فهرست هست."
        assert response.json()["term"]["id"] == existing
        assert response.json()["term"]["state"] == "rejected"
    assert len(terms(client, url)) == 1


@pytest.mark.parametrize("source, target", [
    ("", "معادل"), ("   ", "معادل"), ("Accord", ""), ("Accord", " \n "),
    ("123 - 45", "معادل"), ("a" * 121, "معادل"), ("Accord", "ب" * 201),
], ids=["no-source", "blank-source", "no-target", "blank-target", "no-letters", "long-source", "long-target"])
def test_store_rejects_unusable_text(client, tmp_path, source, target):
    url, _ = setup_book(client, tmp_path)
    response = add(client, url, source, target)
    assert response.status_code == 400
    assert isinstance(response.json()["detail"], str)
    assert terms(client, url) == []


def test_store_approve_edit_reject_and_restore(client, tmp_path):
    url, doc = setup_book(client, tmp_path)
    insert(doc, "Lantern Accord")
    term, = terms(client, url)
    assert change(client, url, term, "approve", target=" ").status_code == 400
    term = change(client, url, term, "save", target="پیمان فانوس").json()
    assert (term["state"], term["target"], term["revision"]) == ("candidate", "پیمان فانوس", 2)
    term = change(client, url, term, "approve", target="پیمان  فانوس‌ها").json()
    assert (term["state"], term["target"], term["revision"]) == ("approved", "پیمان فانوس‌ها", 3)
    # An approved term without a translation would do nothing in the prompt.
    assert change(client, url, term, "save", target="").status_code == 400
    term = change(client, url, term, "reject").json()
    assert (term["state"], term["target"]) == ("rejected", "پیمان فانوس‌ها")
    term = change(client, url, term, "restore").json()
    assert (term["state"], term["target"]) == ("candidate", "پیمان فانوس‌ها")
    assert change(client, url, term, "save", target="").json()["target"] == ""
    assert change(client, url, term, "delete").status_code == 422


def test_store_second_window_cannot_overwrite_a_newer_change(client, tmp_path):
    url, doc = setup_book(client, tmp_path)
    second, _ = upload(client, Path(doc["path"]))
    second = f"/api/document/{second}"
    add(client, url, "Accord", "پیمان")
    stale, = terms(client, second)
    assert change(client, url, stale, "save", target="میثاق").is_success
    for action in ("save", "approve", "reject", "restore"):
        response = change(client, second, stale, action, target="توافق")
        assert response.status_code == 409
        assert response.json()["term"]["target"] == "میثاق"
        assert "دیگری" in response.json()["detail"]
    assert [t["target"] for t in terms(client, second)] == ["میثاق"]


def test_store_a_term_belongs_to_one_book(client, tmp_path):
    url, _ = setup_book(client, tmp_path)
    other, _ = upload(client, TEST_DOCS / "sample.docx")
    term = add(client, url, "Accord").json()
    assert change(client, f"/api/document/{other}", term, "reject").status_code == 404
    assert terms(client, url)[0]["state"] == "approved"


def test_store_delete_book_removes_only_its_terms(client, tmp_path):
    from db.glossary import Glossary
    url, doc = setup_book(client, tmp_path)
    other, _ = upload(client, TEST_DOCS / "sample.docx")
    other = f"/api/document/{other}"
    add(client, url, "Accord")
    kept = add(client, other, "Accord", "پیمان").json()
    assert client.delete(url).is_success
    assert query("select count(*) from terms") == [(1,)]
    assert terms(client, other) == [kept]
    # SQLite may give the next book the same id. A late writer of the deleted book
    # must not reach it.
    assert client.delete(other).is_success
    _, new = upload(client, TEST_DOCS / "sample.pdf")
    assert new["book_id"] == doc["book_id"]
    with pytest.raises(ValueError):
        Glossary(doc["storage"]).add("fa", "Late", "دیر")
    assert query("select count(*) from terms") == [(0,)]


def test_store_upgrade_from_0004_keeps_translations(tmp_path):
    from db.engine import Database
    from db.glossary import Glossary
    from db.translations import SQLiteRepository
    from services.paragraphs import Paragraph, Source
    db = Database(tmp_path / "old.sqlite3")
    db.upgrade("0004")
    storage = old_storage(db)
    p = Paragraph("abc", ("pdf", 1, 0), "Hello there.", (Source(1, 0, 0, 12),), structure_version=1)
    storage.save_page(1, [p])
    key = TranslationKey.for_paragraph(p, "fa")
    repo = SQLiteRepository(storage)
    repo.save(key, Version("سلام"), expected=0)
    before = repo.read(key)
    db.start()
    assert repo.read(key) == before
    assert Glossary(storage).add("fa", "Accord", "پیمان").state == "approved"
    repo.close()
    db.close()


def test_store_a_deleted_candidate_comes_back_as_it_was_decided(client, tmp_path):
    """A search may delete a candidate while the user writes its translation."""
    url, _ = setup_book(client, tmp_path)

    def put(source, target, state):
        return client.post(url + "/terms", json={"source": source, "target": target, "state": state})

    waiting = put("lamp", "چراغ", "candidate").json()
    assert (waiting["state"], waiting["target"], waiting["origin"]) == ("candidate", "چراغ", "manual")
    assert put("gate", "", "rejected").json()["state"] == "rejected"
    assert put("door", "در", "approved").json()["state"] == add(client, url, "wall").json()["state"] == "approved"
    assert put("roof", " ", "approved").status_code == 400
    assert put("roof", "بام", "unknown").status_code == 422
    assert put("Lamp x", "", "rejected").status_code == 200 and put("lamp", "x", "rejected").status_code == 409


# ─── Task 3: which terms are in a text ───────────────────────

def term(source, target=None, state="approved", **more):
    from services.glossary import Term
    values = dict(id=1, source=source, target=source.upper() if target is None else target, suggested=False,
                  state=state, origin="manual", count=None, first_page=None, example=None, revision=1)
    return Term(**{**values, **more})


def selected(text, *sources):
    from services.glossary import select_terms
    return list(select_terms(text, [term(s) for s in sources]))


def test_select_returns_source_and_translation_in_reading_order():
    from services.glossary import select_terms
    terms = [term("drift score", "امتیاز رانش"), term("Mira Sol", "میرا سول"), term("Halden", "هالدن")]
    text = "Mira Sol computed a drift score, then another drift score."
    assert select_terms(text, terms) == {"Mira Sol": "میرا سول", "drift score": "امتیاز رانش"}
    assert list(select_terms(text, terms)) == ["Mira Sol", "drift score"]
    assert select_terms("", terms) == {} and select_terms(text, []) == {}


def test_select_only_approved_terms():
    from services.glossary import select_terms
    terms = [term("Accord", state="candidate"), term("Lantern", state="rejected"), term("Halden", target="")]
    assert select_terms("The Accord of the Lantern in Halden.", terms) == {}


@pytest.mark.parametrize("text, expected", [
    ("The Lantern Accord was signed.", ["Lantern Accord"]),
    ("The Lantern Accord and the Accord of 1901.", ["Lantern Accord", "Accord"]),
    ("Old Lantern Accord rules.", ["Lantern Accord"]),  # not "Old Lantern", which starts earlier
])
def test_select_longest_phrase_wins(text, expected):
    assert selected(text, "Accord", "Lantern Accord", "Old Lantern") == expected


@pytest.mark.parametrize("text", [
    "Two drift scores.", "Its drift score's value.", "The drift scores’ mean.", "Drift score matters.",
    "DRIFT SCORE", "a drift\nscore", "(drift score)", "“drift score”,", "the drift-score idea", "drift score-based",
])
def test_select_accepts_simple_forms(text):
    found = selected(text, "drift score")
    assert found == ([] if "drift-score" in text else ["drift score"])


def test_select_plural_forms():
    assert selected("Many batches of batteries.", "batch", "battery") == ["batch", "battery"]
    assert selected("The Joneses’ house", "Jones") == ["Jones"]
    for source, plural in (("plan", "plans"), ("box", "boxes"), ("class", "classes"), ("dish", "dishes"),
                           ("hero", "heroes"), ("photo", "photos"), ("stomach", "stomachs"), ("story", "stories"),
                           ("GPU", "GPUs"), ("BUS", "BUSes"), ("waltz", "waltzes")):
        assert selected(f"Many {plural} here.", source) == [source], plural


@pytest.mark.parametrize("source, text", [
    ("plan", "The planes landed."), ("car", "She cares."), ("not", "He took notes."), ("Car", "Cares"),
    ("quiet plan", "Two quiet planes."), ("gap", "Two gapes’ width."), ("tim", "Many times."),
])
def test_select_another_word_with_es_is_not_a_plural(source, text):
    assert selected(text, source) == []


def test_select_the_shape_of_an_apostrophe_makes_no_difference():
    assert selected("Reader's Guide", "Reader’s Guide") == ["Reader’s Guide"]


@pytest.mark.parametrize("source, text, found", [
    ("Don", "Don't worry.", False), ("Don", "Don’t worry.", False), ("can", "I CAN'T.", False), ("O", "O'Neil left.", False),
    ("Harrow", "Harrow's gate", True), ("Harrow", "Harrow’ll come.", True), ("Harrow", "Harrow'd gone.", True),
    ("Harrow", "the 'Harrow' gate", True), ("Don", "Don't ask Don.", True), ("O'Neil", "O’Neil left.", True),
    ("drift score", "DRIFT SCORE'S VALUE", True),
])
def test_select_inside_a_contraction(source, text, found):
    assert bool(selected(text, source)) is found


@pytest.mark.parametrize("source, text", [
    ("Harrow", "We met Harrow¹ there."), ("Harrow", "Harrow¹² closed."), ("drift score", "the drift scoreᵃ is"),
    ("drift score", "a drift¹ score"), ("drift score", "two drift scores²."), ("Harrow", "Harrow’s¹ gate"),
    ("Harrow", "gate¹Harrow"),
])
def test_select_a_footnote_mark_is_not_part_of_the_word(source, text):
    assert selected(text, source) == [source]


@pytest.mark.parametrize("text, source", [
    ("The accordion player.", "accord"), ("A discord.", "cord"), ("The cat_id field", "cat"),
    ("scoreboard", "score"), ("He will mark it.", "Will"), ("He will mark it.", "Mark"),
    ("the API2 call", "API"), ("می‌رود", "رود"),
])
def test_select_not_inside_a_word_or_another_meaning(text, source):
    assert selected(text, source) == []


def test_select_case_of_a_single_word_separates_two_terms(client, tmp_path):
    """Will (a person) and will (a document) are two terms, so the list keeps both."""
    assert selected("Will read the will.", "Will", "will") == ["Will", "will"]
    url, _ = setup_book(client, tmp_path)
    assert add(client, url, "Will", "ویل").is_success
    assert add(client, url, "will", "وصیت‌نامه").is_success
    assert add(client, url, "Lantern Accord").is_success
    assert add(client, url, "lantern accord").status_code == 409


def test_select_treats_the_term_as_plain_text():
    assert selected("Use C++ (fast).", "C++", ".*") == ["C++"]


# ─── Task 6: find the terms of a whole book ──────────────────

NAMES = {"Mira Sol": 40, "Lantern Accord": 30, "Halden": 60, "University of Halden": 12, "GTX": 25, "Tavrin": 4}
PHRASES = {"drift score": 30, "signal lamp": 14, "old signal lamp": 9}
WORDS = ("amber basket cellar dinner engine feather garden hollow insect jacket kettle ladder magnet needle "
         "orange pencil quarry ribbon saddle timber urchin velvet willow yellow zephyr anchor barrel candle "
         "dagger ember fabric goblet hammer island jungle kernel lizard marble nettle oyster pillow rabbit "
         "sailor temple umbrella violin walnut bottle copper donkey elbow forest gravel harbor icicle juggler").split()
LINKS = ["and the", "of the", "with a", "in the", "to the", "for a", "is not", "that was"]


def synthetic_pages(count, seed):
    """Prose where only NAMES and PHRASES are terms. Every sentence starts with a capital."""
    rng = random.Random(seed)
    planted = [name for name, times in {**NAMES, **PHRASES}.items() for _ in range(times)]
    rng.shuffle(planted)
    sentences = []
    for i in range(count * 6):
        def words(rng=rng):
            return f"{rng.choice(WORDS)} {rng.choice(LINKS)} {rng.choice(WORDS)}"
        term = planted[i] if i < len(planted) else None
        if term and rng.random() < .25 and term in NAMES:
            text = f"{term} was {words()}."  # a name at the start of a sentence
        elif term:
            text = f"{rng.choice(WORDS).capitalize()} {rng.choice(LINKS)} {term} was {words()}."
        else:
            text = f"{rng.choice(['Then', 'However', 'The', rng.choice(WORDS).capitalize()])} {words()}."
        sentences.append(text)
    rng.shuffle(sentences)
    return [[" ".join(sentences[i:i + 3]), " ".join(sentences[i + 3:i + 6])] for i in range(0, len(sentences), 6)]


def found_in(*texts, prose=True):
    from services.glossary import Passage, find_candidates
    return {f.source: f for f in find_candidates([Passage(i, t, prose) for i, t in enumerate(texts, 1)])}


@pytest.mark.parametrize("seed", range(4))
def test_scan_finds_exactly_the_planted_terms(seed):
    from services.glossary import Passage, find_candidates
    pages = synthetic_pages(150, seed)
    found = {f.source: f.count for f in find_candidates(
        [Passage(n, text, True) for n, page in enumerate(pages, 1) for text in page])}
    assert found == {**NAMES, **PHRASES}


def test_scan_sentence_starts_are_not_names():
    text = ("Timber is heavy. We carried timber. “Velvet is soft,” she said: Velvet again. "
            "However, I saw it. When Mira came, I left. When Mira spoke, I'm sure Mira knew.")
    assert list(found_in(text)) == ["Mira"]


def test_scan_details_come_from_the_first_place():
    found = found_in("Nothing here.", "We met. Then Dr. Tavrin of Halden came in. It rained.", "Later Tavrin left.")
    tavrin = found["Tavrin"]
    assert (tavrin.count, tavrin.first_page) == (2, 2)
    assert tavrin.example == "Then Dr. Tavrin of Halden came in."
    assert "Halden" not in found  # only once
    long = found_in("We " + "walked and " * 60 + "saw Tavrin there " + "and walked " * 60 + "to Tavrin.")["Tavrin"]
    assert "Tavrin" in long.example and len(long.example) <= 200


def test_scan_skips_headings_numbers_and_calendar():
    assert found_in("The Quiet Garden Hours", "The Quiet Garden Hours", "The Quiet Garden Hours", prose=False) == {}
    assert found_in("THE LAST WORD OF ALL.", "THE LAST WORD OF ALL.") == {}
    assert found_in("In Chapter IV, on Monday in May, see Figure 2 and Table 3.",
                    "In Chapter IV, on Monday in May, see Figure 2 and Table 3.") == {}
    # A name that the prose confirms is counted in headings too.
    from services.glossary import Passage, find_candidates
    result, = find_candidates([Passage(1, "Halden at Night", False), Passage(2, "They saw Halden burn.", True)])
    assert (result.source, result.count, result.first_page) == ("Halden", 2, 1)


def test_scan_acronyms_and_possessives():
    found = found_in("The GTX is fast. GTXs are hot. We like Halden's walls and Halden’s towers.")
    assert {k: v.count for k, v in found.items()} == {"GTX": 2, "Halden": 2}


def test_scan_footnote_marks_and_contractions():
    text = ("We saw Harrow¹ and later Harrowᵃ again. Then Harrow slept. He said Don't and she said Don't. "
            "They said Don’t too.")
    assert {source: f.count for source, f in found_in(text).items()} == {"Harrow": 3}


def test_scan_many_names_is_fast():
    """A bibliography can hold thousands of names. Each one is looked for only where its first word is."""
    from services.glossary import Passage, find_candidates
    rng = random.Random(3)
    names = sorted({"".join(rng.choice("abdegiklmnoprstuv") for _ in range(7)).capitalize() for _ in range(4000)})
    passages = [Passage(i // 10 + 1, f"They said that {rng.choice(names)} met {names[i % len(names)]} near the old gate.")
                for i in range(6000)]
    started = time.perf_counter()
    found = find_candidates(passages)
    assert time.perf_counter() - started < 15  # it took 46 seconds when every name was looked for everywhere
    assert len(found) > 3500 and sum(f.count for f in found) > 11000


def test_scan_other_languages_are_refused():
    from services.glossary import NotEnglish
    german = "Der alte Mann ging am Abend durch die Stadt und sah das Haus seiner Mutter im Regen stehen. " * 5
    persian = "پیرمرد شب از میان شهر گذشت و خانهٔ مادرش را در باران دید. " * 5
    for text in (german, persian):
        with pytest.raises(NotEnglish):
            found_in(text)
    assert found_in("") == {}


BOOK = ["We met Mira Sol in Halden.", "Then Mira Sol left Halden.", "The Lantern Accord held.",
        "They read the Lantern Accord aloud."]


def book_pages(tmp_path, texts, name="terms.pdf"):
    return make_pdf(tmp_path, [[(40, 100, text)] for text in texts], name)


def scan(client, url, language="fa"):
    response = client.post(url + "/terms/scan", json={"target_lang": language})
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.text.splitlines() if line]


def test_scan_api_reports_pages_and_saves_candidates(client, tmp_path):
    key, _ = upload(client, book_pages(tmp_path, BOOK))
    url = f"/api/document/{key}"
    events = scan(client, url)
    assert [e["type"] for e in events[:-1]] == ["progress"] * (len(events) - 1)
    assert (events[-2]["page"], events[-2]["total"]) == (4, 4)
    assert events[-1] == {"type": "done", "found": 3, "shown": 3}
    assert {(t["source"], t["count"], t["first_page"], t["state"], t["origin"]) for t in terms(client, url)} == {
        ("Mira Sol", 2, 1, "candidate", "found"), ("Halden", 2, 1, "candidate", "found"),
        ("Lantern Accord", 2, 3, "candidate", "found")}
    assert terms(client, url, "de") == []
    assert client.post(url + "/terms/scan", json={"target_lang": "xx"}).status_code == 422
    # Searching is not reading.
    assert client.get(url + "/info").json()["reading_percent"] == 0


def test_scan_counts_a_paragraph_on_two_pages_once(client, tmp_path):
    pages = [[(40, 740, "They saw Tavrin and")], [(40, 100, "the old Tavrin again.")]]
    key, _ = upload(client, make_pdf(tmp_path, pages))
    scan(client, f"/api/document/{key}")
    result, = terms(client, f"/api/document/{key}")
    assert (result["source"], result["count"], result["first_page"]) == ("Tavrin", 2, 1)


def test_scan_again_keeps_every_decision(client, tmp_path):
    key, doc = upload(client, book_pages(tmp_path, BOOK))
    url = f"/api/document/{key}"
    scan(client, url)
    by_name = {t["source"]: t for t in terms(client, url)}
    change(client, url, by_name["Mira Sol"], "approve", target="میرا سول")
    change(client, url, by_name["Halden"], "reject")
    change(client, url, by_name["Lantern Accord"], "save", target="پیمان")
    add(client, url, "aloud", "بلند")
    insert(doc, "Old Guess")  # an untouched candidate that the book does not hold
    before = {t["source"]: t for t in terms(client, url)}
    assert scan(client, url)[-1] == {"type": "done", "found": 1, "shown": 1}
    after = {t["source"]: t for t in terms(client, url)}
    assert set(after) == {"Mira Sol", "Halden", "Lantern Accord", "aloud"}
    assert (after["aloud"].pop("count"), after["aloud"].pop("first_page")) == (1, 4)
    assert "aloud" in after["aloud"].pop("example")
    for name in ("count", "first_page", "example"):
        before["aloud"].pop(name)
    del before["Old Guess"]
    assert after == before  # the same revisions too, so an open window can still save


def test_scan_list_is_limited_to_the_most_frequent(client, tmp_path, monkeypatch):
    from db import glossary
    monkeypatch.setattr(glossary, "LIST_LIMIT", 2)
    key, _ = upload(client, book_pages(tmp_path, [*BOOK, "And Halden slept."]))
    url = f"/api/document/{key}"
    assert scan(client, url)[-1] == {"type": "done", "found": 3, "shown": 2}
    first = terms(client, url)
    assert [t["source"] for t in first] == ["Halden", "Mira Sol"]
    # After a decision the next search brings the next ones.
    change(client, url, first[0], "reject")
    assert scan(client, url)[-1] == {"type": "done", "found": 2, "shown": 2}
    assert {t["source"] for t in terms(client, url)} == {"Halden", "Mira Sol", "Lantern Accord"}


def scan_events(doc, language="fa"):
    from services.glossary import scan_book
    return scan_book(doc["paragraph_index"], doc["glossary"], language)


def test_scan_stopped_in_the_middle_saves_nothing(client, tmp_path, monkeypatch):
    from services import glossary
    monkeypatch.setattr(glossary, "PROGRESS_SECONDS", 0)
    key, doc = upload(client, book_pages(tmp_path, BOOK))

    async def run():
        events = scan_events(doc)
        assert (await anext(events))["page"] == 1
        await events.aclose()

    asyncio.run(run())
    assert terms(client, f"/api/document/{key}") == []
    assert scan(client, f"/api/document/{key}")[-1]["type"] == "done"


def test_scan_stopped_while_counting_saves_nothing(client, tmp_path, monkeypatch):
    """The last page is read, but the list is not saved yet."""
    from services import glossary
    key, doc = upload(client, book_pages(tmp_path, BOOK))
    insert(doc, "Old Name")
    before = terms(client, f"/api/document/{key}")
    original, counting, finished = glossary.find_candidates, threading.Event(), threading.Event()

    def slow_count(*args):
        counting.set()
        time.sleep(.3)
        try:
            return original(*args)
        finally:
            finished.set()

    monkeypatch.setattr(glossary, "find_candidates", slow_count)

    async def run():
        async def read():
            async for _ in main._moving(scan_events(doc)):
                pass
        task = asyncio.create_task(read())
        await asyncio.to_thread(counting.wait, 5)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.to_thread(finished.wait, 5)
        await asyncio.sleep(.3)

    asyncio.run(run())
    assert terms(client, f"/api/document/{key}") == before
    assert scan(client, f"/api/document/{key}")[-1]["type"] == "done"
    assert terms(client, f"/api/document/{key}") != before


def test_scan_twice_at_the_same_time(client, tmp_path, monkeypatch):
    from services import glossary
    monkeypatch.setattr(glossary, "PROGRESS_SECONDS", 0)
    path = book_pages(tmp_path, BOOK)
    (key, first), (_, second) = upload(client, path), upload(client, path)

    async def run():
        async def last(doc):
            return [e async for e in scan_events(doc)][-1]
        return await asyncio.gather(last(first), last(second))

    assert asyncio.run(run()) == [{"type": "done", "found": 3, "shown": 3}] * 2
    assert len(terms(client, f"/api/document/{key}")) == 3


def test_scan_of_a_book_deleted_meanwhile(client, tmp_path, monkeypatch):
    from services import glossary
    monkeypatch.setattr(glossary, "PROGRESS_SECONDS", 0)
    key, doc = upload(client, book_pages(tmp_path, BOOK))

    async def run():
        events = scan_events(doc)
        await anext(events)
        assert await asyncio.to_thread(client.delete, f"/api/document/{key}")
        return [e async for e in events]

    events = asyncio.run(run())
    assert [e["type"] for e in events] == ["error"] and "بسته" in events[0]["message"]
    assert query("select count(*) from terms") == [(0,)]


def test_scan_of_a_book_in_another_language(client, tmp_path):
    key, _ = upload(client, book_pages(tmp_path, ["Der alte Mann ging durch die Stadt und sah das Haus im Regen."] * 9))
    url = f"/api/document/{key}"
    add(client, url, "Haus", "خانه")
    event = scan(client, url)[-1]
    assert event["type"] == "error" and "انگلیسی" in event["message"]
    assert len(terms(client, url)) == 1


def test_scan_reads_docx_headings_and_pdf_tables(client, tmp_path):
    from docx import Document
    doc = Document()
    doc.add_heading("Halden at Night")
    doc.add_paragraph("They walked to Halden in the rain.")
    doc.save(tmp_path / "t.docx")

    def draw(page):
        page.insert_text((50, 60), "They walked to Halden in the rain.", fontsize=12)
        shaded_table(page, 100, [[["City"], ["People"], ["Note"]], [["Halden"], ["42"], ["Old city"]],
                                 [["Other"], ["7"], ["Small"]]])

    for path in (tmp_path / "t.docx", draw_pdf(tmp_path, draw)):
        key, _ = upload(client, path)
        scan(client, f"/api/document/{key}")
        assert [(t["source"], t["count"]) for t in terms(client, f"/api/document/{key}")] == [("Halden", 2)]


# ─── Task 8: the model suggests translations ─────────────────

MODEL = "qwen3:4b-instruct"


def suggester(mock_ollama, answer, models=(MODEL,)):
    """`answer(terms, body)` gets {key: source} of a batch and returns the reply of the model."""
    batches = []

    async def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": m} for m in models]})
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": []})
        body = json.loads(request.content)
        if "format" not in body or body["stream"]:  # an ordinary translation or chat
            batches.append("user")
            return httpx.Response(200, json={"response": "پاسخ کامل مدل.", "done": True, "done_reason": "stop"})
        items = {k: v["term"] for k, v in json.loads(body["prompt"].splitlines()[-1]).items()}
        batches.append(list(items.values()))
        reply = answer(items, body)
        if asyncio.iscoroutine(reply):
            reply = await reply
        if isinstance(reply, dict):
            reply = json.dumps(reply, ensure_ascii=False)
        if isinstance(reply, str):
            reply = httpx.Response(200, json={"response": reply, "done": True, "done_reason": "stop"})
        return reply

    mock_ollama(handler)
    return batches


def persian(items, body=None):
    return {key: "معادل " + "الف" * (i + 1) for i, key in enumerate(items)}


def suggest(client, url, **body):
    response = client.post(url + "/terms/suggest", json=body)
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.text.splitlines() if line]


def many(doc, count):
    for i in range(count):
        insert(doc, f"Name {chr(65 + i // 26)}{chr(65 + i % 26)}", count=100 - i)


def test_suggest_fills_empty_candidates_in_batches(client, tmp_path, mock_ollama):
    url, doc = setup_book(client, tmp_path)
    many(doc, 10)
    insert(doc, "Mine", target="مال من")
    insert(doc, "Refused", state="rejected")
    batches = suggester(mock_ollama, persian)
    events = suggest(client, url)
    assert [len(b) for b in batches] == [8, 2]
    assert [(e["type"], e["done"], e["total"]) for e in events] == [
        ("progress", 0, 10), ("progress", 8, 10), ("progress", 10, 10), ("done", 10, 10)]
    assert events[-1]["missing"] == []
    rows = {t["source"]: t for t in terms(client, url)}
    first = rows["Name AA"]
    assert (first["target"], first["suggested"], first["state"], first["revision"]) == (
        "معادل الف", True, "candidate", 2)
    assert first in events[1]["terms"] and len(events[1]["terms"]) == 8
    assert (rows["Mine"]["target"], rows["Mine"]["suggested"]) == ("مال من", False)
    assert rows["Refused"]["target"] == ""
    # Approving the suggestion as it is keeps its mark; another text removes it.
    assert change(client, url, first, "approve", target="معادل الف").json()["suggested"] is True
    assert change(client, url, rows["Name AB"], "approve", target="دیگر").json()["suggested"] is False
    assert suggest(client, url) == [{"type": "done", "done": 0, "total": 0, "missing": []}]


def test_suggest_request_describes_the_batch(client, tmp_path, mock_ollama):
    url, doc = setup_book(client, tmp_path)
    insert(doc, "drift score")
    seen = []
    suggester(mock_ollama, lambda items, body: seen.append(body) or persian(items))
    suggest(client, url, model=MODEL)
    body, = seen
    assert body["model"] == MODEL and body["keep_alive"] == "30m"
    assert body["options"]["num_ctx"] == ollama_service.NUM_CTX
    assert "Persian" in body["prompt"] and "About drift score." in body["prompt"]
    # Without this sentence qwen3:4b-instruct wrote {"term": "…"} as the translation, 12 times of 12.
    assert "Each value is a string that holds only the translated term." in body["prompt"]
    keys = list(json.loads(body["prompt"].splitlines()[-1]))
    assert body["format"]["required"] == keys and body["format"]["additionalProperties"] is False


def test_suggest_tells_the_model_the_kind_of_each_term(client, tmp_path, mock_ollama):
    """Without it, the small model spells ordinary phrases out by sound."""
    url, doc = setup_book(client, tmp_path)
    for source in ("drift score", "Lantern Accord", "TMG"):
        insert(doc, source)
    seen = []
    suggester(mock_ollama, lambda items, body: seen.append(body) or persian(items))
    suggest(client, url)
    body, = seen
    entries = json.loads(body["prompt"].splitlines()[-1]).values()
    assert {e["term"]: e["kind"] for e in entries} == {
        "drift score": "phrase", "Lantern Accord": "name", "TMG": "acronym"}
    # A model that never closes its answer must not hold the queue until the request times out.
    assert 0 < body["options"]["num_predict"] <= 1000


@pytest.mark.parametrize("reply", [
    "not json", "[]", '{"other": "معادل"}', lambda key: {key: 5}, lambda key: {key: "  "}, lambda key: {key: "Лантерн"},
    lambda key: {key: "پیمان лан"}, lambda key: {key: "灯笼"}, lambda key: {key: "لانtern"},
    lambda key: {key: "drift score"}, lambda key: {key: "ب" * 300}, lambda key: {key: "123"},
    lambda key: {key: '{"term": "امتیاز"}'}, lambda key: {key: '{"term": "امتیاز'},
], ids=["text", "list", "unknown-key", "number", "blank", "cyrillic", "mixed", "chinese", "mixed-word",
        "untranslated", "long", "digits", "json", "cut-json"])
def test_suggest_unusable_answers_are_not_saved(client, tmp_path, mock_ollama, reply):
    url, doc = setup_book(client, tmp_path)
    number = insert(doc, "drift score")
    suggester(mock_ollama, lambda items, body: reply(*items) if callable(reply) else reply)
    event = suggest(client, url)[-1]
    assert (event["type"], event["missing"]) == ("done", [number])
    row, = terms(client, url)
    assert (row["target"], row["suggested"], row["revision"]) == ("", False, 1)


def test_suggest_keeps_the_good_part_of_an_incomplete_answer(client, tmp_path, mock_ollama):
    url, doc = setup_book(client, tmp_path)
    many(doc, 3)
    suggester(mock_ollama, lambda items, body: {**{k: v for k, v in list(persian(items).items())[:2]}, "extra": "x"})
    event = suggest(client, url)[-1]
    assert event["done"] == 3 and len(event["missing"]) == 1
    assert [bool(t["target"]) for t in terms(client, url)] == [True, True, False]


def test_suggest_cut_answer_is_not_saved(client, tmp_path, mock_ollama):
    url, doc = setup_book(client, tmp_path)
    many(doc, 1)
    suggester(mock_ollama, lambda items, body: httpx.Response(200, json={
        "response": json.dumps(persian(items)), "done": True, "done_reason": "length"}))
    assert len(suggest(client, url)[-1]["missing"]) == 1


@pytest.mark.parametrize("target, good", [("Akkord", True), ("پیمان", False), ("Согласие", False)])
def test_suggest_script_follows_the_target_language(client, tmp_path, mock_ollama, target, good):
    url, doc = setup_book(client, tmp_path)
    insert(doc, "Accord", language="de")
    suggester(mock_ollama, lambda items, body: dict.fromkeys(items, target))
    suggest(client, url, target_lang="de")
    assert terms(client, url, "de")[0]["target"] == (target if good else "")


def test_suggest_does_not_overwrite_the_user(client, tmp_path, mock_ollama):
    url, doc = setup_book(client, tmp_path)
    many(doc, 2)
    insert(doc, "Gone", count=1)

    def answer(items, body):
        first, second, third = terms(client, url)
        change(client, url, first, "approve", target="انتخاب من")
        # Written and cleared again: the row is empty but no longer the one that was sent.
        second = change(client, url, second, "save", target="موقت").json()
        change(client, url, second, "save", target="")
        change(client, url, third, "reject")
        return persian(items)

    suggester(mock_ollama, lambda items, body: asyncio.to_thread(answer, items, body))
    assert suggest(client, url)[-1]["type"] == "done"
    assert [(t["target"], t["state"], t["suggested"]) for t in terms(client, url)] == [
        ("انتخاب من", "approved", False), ("", "candidate", False), ("", "rejected", False)]


@pytest.mark.parametrize("failure, words", [
    (lambda: httpx.Response(500, json={"error": "model requires more system memory"}), "more system memory"),
    (lambda: (_ for _ in ()).throw(httpx.ConnectError("refused")), "ollama serve"),
    (lambda: (_ for _ in ()).throw(httpx.ReadTimeout("")), "مهلت"),
])
def test_suggest_error_keeps_the_finished_batches(client, tmp_path, mock_ollama, failure, words):
    url, doc = setup_book(client, tmp_path)
    many(doc, 10)
    broken = [True]
    batches = suggester(mock_ollama, lambda items, body: failure() if broken and len(batches) == 2 else persian(items))
    events = suggest(client, url)
    assert events[-1]["type"] == "error" and words in events[-1]["message"]
    assert sum(bool(t["target"]) for t in terms(client, url)) == 8
    broken.clear()
    batches.clear()
    assert suggest(client, url)[-1]["total"] == 2
    assert [len(b) for b in batches] == [2]


def test_suggest_missing_model(client, tmp_path, mock_ollama):
    url, doc = setup_book(client, tmp_path)
    many(doc, 1)
    suggester(mock_ollama, persian)
    event = suggest(client, url, model="absent:7b")[-1]
    assert event["type"] == "error" and "ollama pull absent:7b" in event["message"]


def suggestions(doc, language="fa"):
    from services.glossary import suggest_terms
    return suggest_terms(doc["glossary"], language, None)


def test_suggest_lets_the_user_in_between_two_batches(client, tmp_path, mock_ollama):
    _, doc = setup_book(client, tmp_path)
    many(doc, 16)

    async def run():
        waiting = []

        async def answer(items, body):
            if not waiting:
                waiting.append(asyncio.create_task(ollama_service.chat_with_context("Hello", "?")))
                await asyncio.sleep(.05)
            return persian(items)

        batches = suggester(mock_ollama, answer)
        assert [e async for e in suggestions(doc)][-1]["type"] == "done"
        await waiting[0]
        return ["user" if b == "user" else len(b) for b in batches]

    assert asyncio.run(asyncio.wait_for(run(), 10)) == [8, "user", 8]


@pytest.mark.parametrize("where", ["queue", "model"])
def test_suggest_abandoned_work_frees_the_model(client, tmp_path, mock_ollama, where):
    url, doc = setup_book(client, tmp_path)
    many(doc, 2)

    async def run():
        started, stopped = asyncio.Event(), []

        async def answer(items, body):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.append(1)

        batches = suggester(mock_ollama, answer)

        async def consume():
            async for _ in suggestions(doc):
                pass

        if where == "queue":
            async with ollama_service.model_queue.slot():
                task = asyncio.create_task(consume())
                await asyncio.sleep(.2)
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            assert batches == []
        else:
            task = asyncio.create_task(consume())
            await started.wait()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            assert stopped == [1]
        return await asyncio.wait_for(ollama_service.chat_with_context("Hello", "?"), 2)

    assert asyncio.run(asyncio.wait_for(run(), 10)) == "پاسخ کامل مدل."
    assert not any(t["target"] for t in terms(client, url))


def test_suggest_for_a_deleted_book_saves_nothing(client, tmp_path, mock_ollama):
    url, doc = setup_book(client, tmp_path)
    many(doc, 1)

    def answer(items, body):
        assert client.delete(url).is_success
        return persian(items)

    suggester(mock_ollama, lambda items, body: asyncio.to_thread(answer, items, body))
    event = suggest(client, url)[-1]
    assert event["type"] == "error" and "حذف" in event["message"]
    assert query("select count(*) from terms") == [(0,)]


def test_suggest_quiet_stream_keeps_moving(client, tmp_path, mock_ollama):
    """Security software may hold back a silent stream, so blank lines fill the wait."""
    url, doc = setup_book(client, tmp_path)
    many(doc, 1)

    async def answer(items, body):
        await asyncio.sleep(1.2)
        return persian(items)

    suggester(mock_ollama, answer)
    lines = client.post(url + "/terms/suggest", json={}).text.split("\n")
    assert json.loads(lines[0])["done"] == 0 and lines[1:3] == ["", ""]
    assert json.loads(lines[-2])["type"] == "done"


@pytest.mark.parametrize("where", ["queue", "model"])
def test_suggest_dropped_request_frees_the_model(client, tmp_path, mock_ollama, where):
    """The same as above through the response itself, blank lines included."""
    url, doc = setup_book(client, tmp_path)
    many(doc, 1)

    async def run():
        async def answer(items, body):
            await asyncio.Event().wait()

        batches = suggester(mock_ollama, answer)
        hold = ollama_service.model_queue.slot() if where == "queue" else None
        if hold:
            await hold.__aenter__()
        body = main._moving(suggestions(doc))
        received = []

        async def consume():
            async for line in body:
                received.append(line)

        task = asyncio.create_task(consume())
        await asyncio.sleep(.8)
        assert len(received) == 2 and len(batches) == (where == "model")
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if hold:
            await hold.__aexit__(None, None, None)
        return await asyncio.wait_for(ollama_service.chat_with_context("Hello", "?"), 2)

    assert asyncio.run(asyncio.wait_for(run(), 10)) == "پاسخ کامل مدل."


# ─── Task 12: one suggestion for the term in the form ───────

def translate_term(client, url, source, **body):
    response = client.post(url + "/terms/translate", json={"source": source, **body})
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.text.splitlines() if line]


def test_one_suggestion_is_returned_and_not_saved(client, tmp_path, mock_ollama):
    url, doc = setup_book(client, tmp_path)
    insert(doc, "Harrow")
    before = terms(client, url)
    seen = []
    suggester(mock_ollama, lambda items, body: seen.append(body) or dict.fromkeys(items, " «امتیاز انحراف». "))
    text = "The first run was slow. We watched the  Drift Score\nall night. Then it stopped."
    assert translate_term(client, url, "  drift   score ", text=text, model=MODEL) == [
        {"type": "done", "target": "امتیاز انحراف"}]
    body, = seen
    (entry,) = json.loads(body["prompt"].splitlines()[-1]).values()
    assert entry == {"term": "drift score", "kind": "phrase", "example": "We watched the Drift Score all night."}
    assert body["model"] == MODEL and 0 < body["options"]["num_predict"] <= 200
    assert terms(client, url) == before


@pytest.mark.parametrize("text", ["", "Another paragraph."])
def test_one_suggestion_without_a_matching_text_has_no_example(client, tmp_path, mock_ollama, text):
    url, _ = setup_book(client, tmp_path)
    seen = []
    suggester(mock_ollama, lambda items, body: seen.append(body) or persian(items))
    translate_term(client, url, "a+b (c)", text=text)
    (entry,) = json.loads(seen[0]["prompt"].splitlines()[-1]).values()
    assert entry["term"] == "a+b (c)" and entry["example"] == ""


@pytest.mark.parametrize("reply", ["not json", lambda key: {key: "Лантерн"}, lambda key: {key: "drift score"}],
                         ids=["text", "cyrillic", "untranslated"])
def test_one_suggestion_that_is_unusable_is_empty(client, tmp_path, mock_ollama, reply):
    url, _ = setup_book(client, tmp_path)
    suggester(mock_ollama, lambda items, body: reply(*items) if callable(reply) else reply)
    assert translate_term(client, url, "drift score") == [{"type": "done", "target": ""}]


def test_one_suggestion_refuses_bad_requests(client, tmp_path, mock_ollama):
    url, _ = setup_book(client, tmp_path)
    batches = suggester(mock_ollama, persian)
    for body, status in (({"source": "  "}, 400), ({"source": "x" * 121}, 400),
                         ({"source": "lamp", "target_lang": "xx"}, 422)):
        assert client.post(url + "/terms/translate", json=body).status_code == status, body
    assert client.post("/api/document/absent/terms/translate", json={"source": "lamp"}).status_code == 404
    assert batches == []


def test_one_suggestion_reports_what_went_wrong(client, tmp_path, mock_ollama):
    url, _ = setup_book(client, tmp_path)
    suggester(mock_ollama, persian)
    event, = translate_term(client, url, "lamp", model="absent:7b")
    assert event["type"] == "error" and "ollama pull absent:7b" in event["message"]

    def refuse(request):
        raise httpx.ConnectError("refused")

    mock_ollama(refuse)
    ollama_service._models_cache = None
    event, = translate_term(client, url, "lamp")
    assert event["type"] == "error" and "ollama serve" in event["message"]


def test_one_suggestion_goes_before_the_background_work(client, tmp_path, mock_ollama):
    """The user waits for this one, so it passes the long list of suggestions."""
    from services.glossary import suggest_term
    _, doc = setup_book(client, tmp_path)
    many(doc, 24)

    async def run():
        waiting = []

        async def answer(items, body):
            if not waiting:
                waiting.append(asyncio.create_task(anext(suggest_term("lamp", "", "fa", None))))
                await asyncio.sleep(.05)
            return persian(items)

        batches = suggester(mock_ollama, answer)
        assert [e async for e in suggestions(doc)][-1]["type"] == "done"
        assert (await waiting[0])["target"]
        return [b if b == ["lamp"] else len(b) for b in batches]

    assert asyncio.run(asyncio.wait_for(run(), 10)) == [8, ["lamp"], 8, 8]


@pytest.mark.parametrize("where", ["queue", "model"])
def test_one_suggestion_dropped_request_frees_the_model(client, tmp_path, mock_ollama, where):
    from services.glossary import suggest_term

    async def run():
        async def answer(items, body):
            await asyncio.Event().wait()

        batches = suggester(mock_ollama, answer)
        hold = ollama_service.model_queue.slot() if where == "queue" else None
        if hold:
            await hold.__aenter__()

        async def consume():
            async for _ in main._moving(suggest_term("lamp", "", "fa", None)):
                pass

        task = asyncio.create_task(consume())
        await asyncio.sleep(.3)
        assert len(batches) == (where == "model")
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if hold:
            await hold.__aexit__(None, None, None)
        return await asyncio.wait_for(ollama_service.chat_with_context("Hello", "?"), 2)

    assert asyncio.run(asyncio.wait_for(run(), 10)) == "پاسخ کامل مدل."


# ─── Task 10: translated paragraphs without the approved translation ───

def mismatches(client, url, language="fa"):
    response = client.get(url + "/terms/mismatches", params={"target_lang": language})
    assert response.status_code == 200, response.text
    return {int(k): v for k, v in response.json()["mismatches"].items()}


def translate(doc, paragraph, text, language="fa", kind="raw", cells=None):
    repo = doc["paragraphs"].repo
    key = TranslationKey.for_paragraph(paragraph, language)
    return repo.save(key, Version(text, kind, cells=cells), expected=repo.read(key).revision)


@pytest.mark.parametrize("target, translated, missing", [
    ("پیش‌نویس کاری", "این پیش‌نویس کاری است.", False),
    ("پیش‌نویس کاری", "این پیش نویس کاری است.", False),  # a space for the half-space
    ("پیش‌نویس کاری", "این پیشنویس‌ کاری‌ها را دید.", False),  # joined, and in the plural
    ("پیش نویس کاری", "این پیش‌نویسِ کاریِ اوست.", False),  # vowel signs
    ("نسخهٔ اوّل", "نسخه اول را دید.", False),
    ("کتاب یکی", "كتاب يكي بود.", False),  # Arabic keyboard
    ("GPT ۴", "مدل gpt 4 آمد.", False),
    ("پیش‌نویس کاری", "این نسخهٔ کاری است.", True),
    ("تاب", "این کتاب است.", True),  # inside another word
    ("تاب", "و «تاب» خورد.", False),
    ("تاب", "این بی‌تاب است.", False),
], ids=range(11))
def test_mismatch_ignores_the_way_of_writing(target, translated, missing):
    from services.glossary import has_translation
    assert has_translation(translated, target, "fa") is not missing


@pytest.mark.parametrize("translated, found", [
    ("فتح النافذة بهدوء", True), ("نظر من نافذة", True), ("وبالنافذة أيضا", True), ("للنافذة ضوء", True),
    ("فتح الباب", False)])
def test_mismatch_accepts_the_arabic_article(translated, found):
    from services.glossary import has_translation
    assert has_translation(translated, "نافذة", "ar") is found


@pytest.mark.parametrize("target, translated, found", [
    ("漂移分数", "我们测量漂移分数。", True), ("漂移分数", "漂移分数很高。", True), ("漂移分数", "看漂移 分数", True),
    ("漂移分数", "分数很高。", False), ("漂移分数", "使用GPT漂移分数", True), ("GPT", "使用GPT模型。", True),
    ("GPT", "使用NanoGPT模型。", False)])
def test_mismatch_finds_a_chinese_translation_inside_a_sentence(target, translated, found):
    from services.glossary import has_translation
    assert has_translation(translated, target, "zh") is found


@pytest.mark.parametrize("language, target, translated, found", [
    ("ru", "Москва", "Он живёт в Москве.", True), ("ru", "Москва", "Мы видели Москву.", True),
    ("ru", "оценка дрейфа", "Две оценки дрейфа.", True), ("ru", "Новая волна", "о Новой волне", True),
    ("ru", "Санкт-Петербург", "в Санкт-Петербурге", True), ("ru", "дом", "в доме", True), ("ru", "GPT", "модель GPT", True),
    ("ru", "Москва", "Он живёт в Киеве.", False), ("ru", "оценка дрейфа", "оценка риска", False),
    ("ru", "дом", "рядом", False), ("ru", "GPT", "модель GP", False),
    ("tr", "Işık", "ışık burada", True), ("tr", "ışık", "Işık burada", True), ("tr", "İzmir", "izmir'de", True),
    ("tr", "kitap", "Kitabı okudu.", True), ("tr", "renk", "rengi", True), ("tr", "kitap", "defter", False),
    ("tr", "ışık", "gölge", False)])
def test_mismatch_accepts_the_grammar_of_the_language(language, target, translated, found):
    from services.glossary import has_translation
    assert has_translation(translated, target, language) is found


def test_mismatch_lists_translated_paragraphs_of_approved_terms(client, tmp_path):
    lines = ["The lamp was lit.", "A second lamp was not.", "Nobody saw the lamps.", "The harbour slept."]
    key, doc = upload(client, make_pdf(tmp_path, [[(40, 100, a), (40, 400, b)] for a, b in zip(lines[::2], lines[1::2])]))
    url = f"/api/document/{key}"
    assert mismatches(client, url) == {}
    lamp = add(client, url, "lamp", "چراغ").json()
    harbour = add(client, url, "harbour", "بندر").json()
    insert(doc, "lit", target="روشن")  # not approved
    first, second = doc["paragraph_index"].page(1)
    third, fourth = doc["paragraph_index"].page(2)
    assert mismatches(client, url) == {}  # nothing is translated yet
    translate(doc, first, "فانوس روشن بود.")
    translate(doc, second, "چراغ دوم خاموش بود.")
    translate(doc, third, "کسی فانوس‌ها را ندید.", kind="edited")
    translate(doc, fourth, "Der Hafen schlief.", language="de")
    assert mismatches(client, url) == {lamp["id"]: {"count": 2, "places": [
        {"paragraph_id": first.paragraph_id, "page": 1, "text": "فانوس روشن بود."},
        {"paragraph_id": third.paragraph_id, "page": 2, "text": "کسی فانوس‌ها را ندید."}]}}
    assert mismatches(client, url, "de") == {}
    # Translating again, editing the text and changing the term all count at once.
    translate(doc, first, "چراغ روشن بود.")
    assert [p["page"] for p in mismatches(client, url)[lamp["id"]]["places"]] == [2]
    lamp = change(client, url, lamp, "save", target="فانوس").json()
    assert mismatches(client, url)[lamp["id"]]["count"] == 2
    change(client, url, lamp, "reject")
    assert mismatches(client, url) == {}
    translate(doc, fourth, "لنگرگاه خواب بود.")
    assert list(mismatches(client, url)) == [harbour["id"]]


def test_mismatch_keeps_the_longer_term_apart(client, tmp_path):
    key, doc = upload(client, make_pdf(tmp_path, [[(40, 100, "The working draft was lost.")]]))
    url = f"/api/document/{key}"
    add(client, url, "draft", "طرح")
    longer = add(client, url, "working draft", "پیش‌نویس کاری").json()
    p, = doc["paragraph_index"].page(1)
    translate(doc, p, "پیش‌نویس کاری گم شد.")
    assert mismatches(client, url) == {}
    translate(doc, p, "نسخهٔ کاری گم شد.")
    assert list(mismatches(client, url)) == [longer["id"]]


def test_mismatch_in_a_table_is_checked_cell_by_cell(client, tmp_path):
    rows_ = [[["Category"], ["Old way"], ["New way"]], [["Speed"], ["Lamp oil"], ["Needs skill"]],
             [["Dataset"], ["More about"], ["Less about"]], [["Tuning"], ["Useful"], ["Very useful"]]]
    key, doc = upload(client, draw_pdf(tmp_path, lambda page: shaded_table(page, rows=rows_)))
    url = f"/api/document/{key}"
    p, = doc["paragraph_index"].page(1)
    assert p.kind == "table"
    lamp = add(client, url, "lamp oil", "روغن چراغ").json()
    add(client, url, "way Speed", "x")  # only across two cells

    def grid(cell):
        return tuple(tuple(cell if (r, c) == (1, 1) else "متن" for c in range(3)) for r in range(4))

    translate(doc, p, "روغن چراغ", cells=grid("روغن چراغ"))
    assert mismatches(client, url) == {}
    translate(doc, p, "روغن چراغ", cells=grid("نفت"))
    assert mismatches(client, url)[lamp["id"]]["count"] == 1
    # The table never gets a translation that changes its numbers, so it is not asked for one.
    assert change(client, url, lamp, "save", target="روغن ۲").is_success
    assert mismatches(client, url) == {}


def test_mismatch_in_a_paragraph_also_covers_translations_with_numbers(client, tmp_path):
    key, doc = upload(client, make_pdf(tmp_path, [[(40, 100, "The lamp oil was gone.")]]))
    term = add(client, f"/api/document/{key}", "lamp oil", "روغن ۲").json()
    translate(doc, doc["paragraph_index"].page(1)[0], "نفت تمام شد.")
    assert mismatches(client, f"/api/document/{key}")[term["id"]]["count"] == 1


def test_mismatch_of_a_deleted_book_and_an_unknown_language(client, tmp_path):
    url, _ = setup_book(client, tmp_path)
    assert client.get(url + "/terms/mismatches", params={"target_lang": "xx"}).status_code == 422
    client.delete(url)
    assert client.get(url + "/terms/mismatches").status_code == 404


def test_mismatch_of_a_whole_book_is_fast(client, tmp_path):
    """5000 translated paragraphs and 150 approved terms, and a long list is cut short."""
    import time
    from db.models import Page, Piece, StoredParagraph, Translation
    url, doc = setup_book(client, tmp_path)
    sid = doc["storage"].structure_id
    rng = random.Random(7)
    words = ["".join(rng.choices("abcdefghijklmnop", k=6)) for _ in range(400)]
    names = [" ".join(rng.sample(words, 2)) for _ in range(149)]
    expected = 0
    with main.app.state.db.session(write=True) as session:
        session.add_all(Page(structure_id=sid, page=n, indexed=True) for n in range(10, 510))
        session.flush()
        for i in range(5000):
            lamp, right = rng.random() < .1, rng.random() < .5
            text = " ".join(rng.choices(words, k=60)) + (" the lamp." if lamp else ".")
            pid = f"p{i}"
            session.add(StoredParagraph(paragraph_id=pid, structure_id=sid, anchor=[], content_hash="x", text=text,
                                        kind="paragraph", translatable=True))
            session.add(Translation(paragraph_id=pid, target_language="fa", revision=1, state="completed", kind="raw",
                                    text="کلمه " * 60 + ("چراغ" if right else "")))
            expected += lamp and not right
        session.flush()
        session.add_all(Piece(paragraph_id=f"p{i}", ordinal=0, structure_id=sid, page=10 + i // 10, block=i % 10,
                              start=0, end=1) for i in range(5000))
    for name in names:
        insert(doc, name, target="معادل", state="approved")
    lamp = add(client, url, "lamp", "چراغ").json()
    times = []
    for _ in range(3):  # the best of three: another test may be using the processor
        started = time.perf_counter()
        result = mismatches(client, url)[lamp["id"]]
        times.append(time.perf_counter() - started)
    assert result["count"] == expected > 100
    pages = [p["page"] for p in result["places"]]
    assert len(pages) == 50 and pages == sorted(pages)
    assert all(len(p["text"]) <= 200 for p in result["places"])
    assert min(times) < 1, times
