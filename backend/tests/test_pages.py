import pytest

from services import docx_service, pdf_service
from conftest import TEST_DOCS


def _upload(client, name):
    with (TEST_DOCS / name).open("rb") as f:
        response = client.post("/api/upload", files={"file": (name, f)})
    assert response.status_code == 200
    return response.json()["document_id"]


def test_pdf_page_has_text_and_image(client):
    doc_id = _upload(client, "sample.pdf")

    body = client.get(f"/api/document/{doc_id}/page/1").json()

    assert body["page"] == 1
    assert body["text"]
    assert body["image"]


def test_page_out_of_range_returns_400(client):
    doc_id = _upload(client, "sample.pdf")

    response = client.get(f"/api/document/{doc_id}/page/999")

    assert response.status_code == 400
    assert "999" in response.json()["detail"]


def test_file_can_be_deleted_after_out_of_range(client, tmp_upload_dir):
    doc_id = _upload(client, "sample.pdf")
    client.get(f"/api/document/{doc_id}/page/999")

    # on Windows a file that is still open cannot be deleted
    response = client.delete(f"/api/document/{doc_id}")

    assert response.status_code == 200
    assert list(tmp_upload_dir.iterdir()) == []


def test_docx_page_out_of_range_returns_400(client):
    doc_id = _upload(client, "sample.docx")

    response = client.get(f"/api/document/{doc_id}/page/999")

    assert response.status_code == 400


def test_pdf_closed_even_when_page_out_of_range(tmp_path):
    pdf = tmp_path / "copy.pdf"
    pdf.write_bytes((TEST_DOCS / "sample.pdf").read_bytes())

    try:
        pdf_service.get_pdf_page_text(str(pdf), 999)
    except ValueError as e:
        kept = e  # a live traceback keeps the function's local variables alive
    assert kept

    pdf.unlink()  # PermissionError on Windows if the PDF were still open
    assert not pdf.exists()


def test_docx_parsed_once(client, monkeypatch):
    real_document = docx_service.Document
    calls = []

    def counting_document(path):
        calls.append(path)
        return real_document(path)

    monkeypatch.setattr(docx_service, "Document", counting_document)
    doc_id = _upload(client, "sample.docx")

    for _ in range(3):
        assert client.get(f"/api/document/{doc_id}/page/1").status_code == 200

    assert len(calls) == 1


def test_document_profiles_are_isolated(client, tmp_path):
    import main
    from pdf_fixtures import make_pdf

    def profile(title):
        path = make_pdf(tmp_path, [[(30, 30, title)]] * 3, title + ".pdf")
        doc_id = client.post("/api/upload", files={"file": (path.name, path.read_bytes())}).json()["document_id"]
        return main.documents[doc_id]["profile"]

    first = profile("First")
    second = profile("Second")
    assert first and second and first.isdisjoint(second)


def upload_path(client, path):
    response = client.post("/api/upload", files={"file": (path.name, path.read_bytes())})
    assert response.status_code == 200
    return response.json()["document_id"]


def upload_book(client, tmp_path, count=4):
    from pdf_fixtures import make_pdf

    return upload_path(client, make_pdf(tmp_path, [
        [(30, 30, "Book"), (40, 100, f"Sample {n}\ntext."), (40, 770, str(n))]
        for n in range(1, count + 1)
    ]))


def get_page(client, doc_id, number=1, text_only=True):
    response = client.get(f"/api/document/{doc_id}/page/{number}", params={"text_only": text_only})
    assert response.status_code == 200
    return response.json()


def assert_page_text(client, doc_id, number, expected):
    normal = get_page(client, doc_id, number, text_only=False)
    text_only = get_page(client, doc_id, number, text_only=True)
    assert normal["page"] == text_only["page"] == number
    assert normal["text"] == text_only["text"]
    assert normal["text"].split() == expected.split()


@pytest.mark.parametrize("values", [(51, 52, 53), (542, 720, 381)])
@pytest.mark.parametrize("value_x", [300, 540])
def test_preserves_two_cell_totals_above_folios(client, tmp_path, values, value_x):
    from pdf_fixtures import make_pdf

    doc_id = upload_path(client, make_pdf(tmp_path, [
        [(40, 150, f"Report {n}"), (40, 750, "Total"), (value_x, 750, str(value)),
         (540, 780, str(n))]
        for n, value in enumerate(values, 1)
    ]))
    for n, value in enumerate(values, 1):
        assert_page_text(client, doc_id, n, f"Report {n} Total {value}")


@pytest.mark.parametrize("x,y", [(300, 775), (540, 750), (540, 780)])
def test_keeps_labeled_values_without_clear_folio(client, tmp_path, x, y):
    from pdf_fixtures import make_pdf

    doc_id = upload_path(client, make_pdf(tmp_path, [
        [(40, 150, "Report"), (40, y, "Balance"), (x, y, str(n + 50))]
        for n in range(1, 4)
    ]))
    for n in range(1, 4):
        assert_page_text(client, doc_id, n, f"Report Balance {n + 50}")


@pytest.mark.parametrize("size,font", [(22, "hebo"), (22, "helv"), (12, "hebo")])
def test_preserves_numeric_year_headings(client, tmp_path, size, font):
    from pdf_fixtures import make_pdf

    doc_id = upload_path(client, make_pdf(tmp_path, [
        [(40, 45, str(2020 + n), size, font), (40, 150, f"Report {n}"),
         (540, 780, str(n))]
        for n in range(1, 4)
    ]))
    for n in range(1, 4):
        assert_page_text(client, doc_id, n, f"{2020 + n} Report {n}")


@pytest.mark.parametrize("first_y", [780, 30])
def test_keeps_ambiguous_folio_candidates(client, tmp_path, first_y):
    from pdf_fixtures import make_pdf

    doc_id = upload_path(client, make_pdf(tmp_path, [
        [(40, 150, "Body"), (40, first_y, str(n + 50)), (540, 780, str(n))]
        for n in range(1, 4)
    ]))
    for n in range(1, 4):
        assert_page_text(client, doc_id, n, f"Body {n + 50} {n}")


def test_preserves_sequential_totals_above_page_numbers(client, tmp_path):
    from pdf_fixtures import make_pdf

    doc_id = upload_path(client, make_pdf(tmp_path, [
        [(40, 150, f"Report {n}"), (40, 750, f"Total    {50 + n}"), (540, 780, str(n))]
        for n in range(1, 4)
    ]))
    for n in range(1, 4):
        assert_page_text(client, doc_id, n, f"Report {n} Total {50 + n}")


def test_preserves_numbered_chapter_titles_with_separate_folios(client, tmp_path):
    from pdf_fixtures import make_pdf

    doc_id = upload_path(client, make_pdf(tmp_path, [
        [(40, 45, f"Chapter    {n}", 22, "hebo"), (40, 150, f"Story {n}"),
         (540, 780, str(n))]
        for n in range(1, 4)
    ]))
    for n in range(1, 4):
        assert_page_text(client, doc_id, n, f"Chapter {n} Story {n}")


def test_page_api_returns_clean_text(client, tmp_path, mock_ollama):
    requests = mock_ollama(lambda req: None)
    doc_id = upload_book(client, tmp_path)
    assert get_page(client, doc_id) == {"page": 1, "image": None, "text": "Sample 1 text."}
    assert not requests


def test_text_only_matches_normal_request(client, tmp_path):
    doc_id = upload_book(client, tmp_path)
    assert get_page(client, doc_id, 2)["text"] == get_page(client, doc_id, 2, False)["text"] == "Sample 2 text."


def test_pdf_image_is_preserved(client, tmp_path):
    import main

    doc_id = upload_book(client, tmp_path)
    body = get_page(client, doc_id, 3, False)
    assert body["image"] == pdf_service.get_pdf_page_image(main.documents[doc_id]["path"], 3)
    assert body["page"] == 3


def test_empty_page_remains_empty(client, tmp_path):
    from pdf_fixtures import make_pdf

    doc_id = upload_path(client, make_pdf(tmp_path, [[]]))
    body = get_page(client, doc_id, 1, False)
    assert body["image"] and body["text"] == ""


def test_page_cache_avoids_reprocessing(client, tmp_path, monkeypatch):
    import main

    doc_id = upload_book(client, tmp_path)
    get_page(client, doc_id, 2)
    cache = main.documents[doc_id]["page_cache"]
    assert "Book" in cache[2].raw_text and cache[2].clean_text == "Sample 2 text."
    monkeypatch.setattr(pdf_service, "_process", lambda *args: pytest.fail("reprocessed"))
    assert get_page(client, doc_id, 2)["text"] == "Sample 2 text."


def test_page_cache_is_bounded(client, tmp_path):
    import main

    doc_id = upload_book(client, tmp_path, 23)
    for n in range(1, 20):
        get_page(client, doc_id, n)
    get_page(client, doc_id, 1)
    get_page(client, doc_id, 21)
    cache = main.documents[doc_id]["page_cache"]
    assert len(cache) == 20 and 1 in cache and 3 not in cache


def test_document_delete_clears_cache(client, tmp_path):
    import main

    doc_id = upload_book(client, tmp_path)
    get_page(client, doc_id)
    cache = main.documents[doc_id]["page_cache"]
    assert cache
    assert client.delete(f"/api/document/{doc_id}").status_code == 200
    assert doc_id not in main.documents and not cache


def test_concurrent_page_reads_are_consistent(client, tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    doc_id = upload_book(client, tmp_path)
    numbers = [2, 1, 2, 4, 3, 1]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda n: get_page(client, doc_id, n)["text"], numbers))
    assert results == [f"Sample {n} text." for n in numbers]


def test_docx_behavior_unchanged(client):
    body = get_page(client, _upload(client, "sample.docx"), 1, False)
    assert "Deep Learning Overview" in body["text"] and body["image"] is None


def test_epub_behavior_unchanged(client, tmp_path):
    from test_epub import _chapter, _make_epub

    chapter = _chapter("First", ["Original content."])
    path = tmp_path / "test.epub"
    _make_epub(path, [chapter], [chapter])
    body = get_page(client, upload_path(client, path), 1, False)
    assert "Original content." in body["text"] and body["image"] is None
