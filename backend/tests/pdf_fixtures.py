import random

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


SHADE = (.93, .95, .96)


def shaded_table(page, top=100, rows=None, xs=(50, 180, 330, 540), *, size=12, shade=None, skip=()):
    """Draw a table marked only by background colour: no rules, white rows between bands.

    `rows` holds cells as lists of lines. `skip` lists (row, column) cells without a fill.
    """
    rows = rows or [
        [["Category"], ["Old way"], ["New way"]],
        [["Modeling", "and training"], ["Needs skill", "to train", "a model"], ["Skill is", "optional"]],
        [["Dataset"], ["More about", "features"], ["Less about", "features"]],
        [["Speed", "tuning"], ["Useful"], ["Very useful"]],
    ]
    shade = {0, 2} if shade is None else shade
    y = top
    for r, row in enumerate(rows):
        bottom = y + 20 + 20 * max(map(len, row))
        for c, lines in enumerate(row):
            if r in shade and (r, c) not in skip:
                page.draw_rect((xs[c], y, xs[c + 1], bottom), color=None, fill=SHADE)
        for c, lines in enumerate(row):
            for i, text in enumerate(lines):
                page.insert_text((xs[c] + 7, y + 24 + 20 * i), text, fontsize=size,
                                 fontname="hebo" if r == 0 else "helv")
        y = bottom
    return y


def draw_pdf(tmp_path, draw, name="drawn.pdf"):
    path = tmp_path / name
    with fitz.open() as doc:
        draw(doc.new_page(width=600, height=800))
        doc.save(path)
    return path


def tight_table(page, rows, step=16, *, shade=(), skip=(), rules=(), top=100, size=10,
                xs=(50, 200, 350, 500)):
    """Draw one-line rows at a fixed step. `rules` lists rows with a line under them."""
    for r, row in enumerate(rows):
        y = top + step * r
        for c, text in enumerate(row):
            if r in shade and (r, c) not in skip:
                page.draw_rect((xs[c], y, xs[c + 1], y + step), color=None, fill=SHADE)
            if text:
                page.insert_text((xs[c] + 6, y + step / 2 + 4), text, fontsize=size)
        if r in rules:
            page.draw_line((xs[0], y + step), (xs[-1], y + step))
    return top + step * len(rows)


def random_table(seed):
    """A shaded table with random spacing, colours and wrapped cells: (draw, expected cells)."""
    rng = random.Random(seed)
    words = "small tools people paper cards lists group reading rooms plain simple local table".split()
    size, pad = rng.choice([8, 9, 10, 11, 12]), rng.choice([2, 3, 4, 5, 7, 9])
    lead, cols, count = rng.choice([1.15, 1.2, 1.3]) * size, rng.randint(2, 5), rng.randint(3, 8)
    shade = rng.choice([range(0, count, 2), range(1, count, 2), [0], [0, count - 1],
                        [r for r in range(count) if r % 4 < 2]])
    rules, head = rng.random() < .3, pad * rng.choice([1, 1, 1.5])
    wrapped, width = rng.choice([0, .3, .6]), 480 / cols
    rows = []
    for r in range(count):
        row = [[rng.choice(words) for _ in range(rng.randint(2, 4) if r and rng.random() < wrapped else 1)]
               for _ in range(cols)]
        if 0 < r < count - 1 and rng.random() < .2:  # A last row with one cell looks like a note.
            row[rng.randrange(1, cols)] = []
        rows.append([[cell[0].capitalize(), *cell[1:]] if cell else [] for cell in row])

    def draw(page):
        y = 100
        for r, row in enumerate(rows):
            inset = pad if r else head
            bottom = y + 2 * inset + lead * max(map(len, row))
            for c, cell in enumerate(row):
                if r in shade:
                    page.draw_rect((50 + c * width, y, 50 + (c + 1) * width, bottom), color=None, fill=SHADE)
                for i, text in enumerate(cell):
                    page.insert_text((56 + c * width, y + inset + lead * i + .85 * size), text, fontsize=size)
            y = bottom
            if rules:
                page.draw_line((50, y), (530, y), width=.5)

    return draw, [["\n".join(cell) for cell in row] for row in rows]
