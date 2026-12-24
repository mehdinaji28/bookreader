import pytest

from pdf_fixtures import make_pdf
from services import pdf_service


@pytest.fixture
def page(tmp_path):
    path = make_pdf(tmp_path, [[], [(50, 100, "Title", 20, "hebo"), (50, 150, "Body")]])
    return pdf_service.read_structure(path, 2)


def test_extracts_structured_lines(page):
    line = page.blocks[0].lines[0]
    assert line.text == "Title"
    assert line.bbox[0] == 50 and line.bbox[1] < 100 < line.bbox[3]


def test_preserves_raw_text(page):
    assert page.raw_text == "Title\nBody"


def test_extracts_font_metadata(page):
    line = page.blocks[0].lines[0]
    assert line.is_bold and line.font_size == 20 and "Helvetica" in line.font_name


def test_image_only_page_has_no_text(tmp_path):
    path = make_pdf(tmp_path, [[]])
    page = pdf_service.read_structure(path, 1)
    assert not page.has_text and not page.blocks and page.raw_text == ""
    assert pdf_service.get_pdf_page_image(path, 1)


def test_page_number_is_preserved(page):
    assert page.page_number == page.blocks[1].lines[0].page_number == 2
