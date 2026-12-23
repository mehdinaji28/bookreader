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
