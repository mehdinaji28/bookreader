import os
import subprocess
import sys
from pathlib import Path

import main
from conftest import TEST_DOCS


def test_upload_pdf_page_count(client, tmp_upload_dir):
    pdf = TEST_DOCS / "sample.pdf"
    with pdf.open("rb") as f:
        response = client.post(
            "/api/upload", files={"file": ("sample.pdf", f, "application/pdf")}
        )

    assert response.status_code == 200
    body = response.json()
    assert body["filename"] == "sample.pdf"
    assert body["file_type"] == "pdf"
    assert body["total_pages"] == 1
    # the file was saved in the temporary folder, not in the real uploads
    assert len(list(tmp_upload_dir.iterdir())) == 1


def _upload(client, name="sample.pdf"):
    with (TEST_DOCS / name).open("rb") as f:
        return client.post("/api/upload", files={"file": (name, f)})


def test_upload_dir_independent_of_cwd(tmp_path):
    backend = Path(__file__).resolve().parents[1]
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    env = {**os.environ, "PYTHONPATH": str(backend)}
    # run from an unrelated folder; importing main must not create anything there
    result = subprocess.run(
        [sys.executable, "-c", "import main; print(main.UPLOAD_DIR)"],
        cwd=elsewhere,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )

    assert Path(result.stdout.strip()) == backend / "uploads"
    assert list(elsewhere.iterdir()) == []


def test_upload_too_large_413(client, tmp_upload_dir, monkeypatch):
    monkeypatch.setattr(main, "MAX_UPLOAD_BYTES", 1000)

    response = client.post("/api/upload", files={"file": ("big.pdf", b"x" * 2000)})

    assert response.status_code == 413
    assert "MB" in response.json()["detail"]
    assert list(tmp_upload_dir.iterdir()) == []  # nothing half-written is left


def test_delete_document_removes_file(client, tmp_upload_dir):
    doc_id = _upload(client).json()["document_id"]
    assert len(list(tmp_upload_dir.iterdir())) == 1

    response = client.delete(f"/api/document/{doc_id}")

    assert response.status_code == 200
    assert list(tmp_upload_dir.iterdir()) == []
    assert client.get(f"/api/document/{doc_id}/info").status_code == 404


def test_delete_unknown_document_404(client):
    response = client.delete("/api/document/no-such-id")

    assert response.status_code == 404


def test_delete_failure_keeps_document(client, tmp_upload_dir, monkeypatch):
    doc_id = _upload(client).json()["document_id"]
    real_unlink = Path.unlink

    def locked(self, *args, **kwargs):
        raise PermissionError(32, "The process cannot access the file")

    monkeypatch.setattr(Path, "unlink", locked)
    failed = client.delete(f"/api/document/{doc_id}")

    assert failed.status_code == 409
    assert failed.json()["detail"]
    assert client.get(f"/api/document/{doc_id}/info").status_code == 200  # still known

    monkeypatch.setattr(Path, "unlink", real_unlink)
    retried = client.delete(f"/api/document/{doc_id}")

    assert retried.status_code == 200
    assert list(tmp_upload_dir.iterdir()) == []
