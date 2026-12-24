import fitz


def make_pdf(tmp_path, pages, name="book.pdf", *, heights=None):
    path = tmp_path / name
    with fitz.open() as doc:
        for i, rows in enumerate(pages):
            page = doc.new_page(width=600, height=800 if heights is None else heights[i])
            for x, y, text, *style in rows:
                size, font = style or (12, "helv")
                page.insert_text((x, y), text, fontsize=size, fontname=font)
            if not rows:
                pix = fitz.Pixmap(fitz.csRGB, (0, 0, 10, 10), False)
                pix.clear_with(120)
                page.insert_image((30, 30, 100, 100), pixmap=pix)
        doc.save(path)
    return path
