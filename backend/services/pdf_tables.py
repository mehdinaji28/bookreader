"""Group local PDF geometry before paragraph cleanup, without model calls."""
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
from itertools import groupby
import logging
import re
from statistics import mean, median_low

import fitz

from .markers import plain
from .paragraphs import SUPERSCRIPTS
from .pdf_structure import PDFBlock

EDGE = 3  # Points between two edges that are drawn as one.
INSET = 4  # Cell text starts inside its cell. A note starts at the table's edge.


def _inside(line, box):
    a, b, c, d = line.bbox
    x, y = (a + c) / 2, (b + d) / 2
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def _grid_from_lines(members, xs, ys):
    """Keep every extracted text run when the PDF grid extractor lost text."""
    grid = [[""] * len(xs) for _ in ys]
    for row in _baselines(members):
        for line in row:
            x, top, _, bottom = line.bbox
            r = max(0, bisect_right(ys, (top + bottom) / 2) - 1)
            c = max(0, bisect_right(xs, x + .2 * line.font_size) - 1)
            grid[r][c] = (grid[r][c] + "\n" + line.text.strip()).strip()
    return grid


def _spans(table, xs, ys):
    spans = {}
    for r, row in enumerate(table.rows):
        for c, box in enumerate(row.cells):
            if box is None:
                continue
            end_r = bisect_right(ys, box[3] - .5)
            end_c = bisect_right(xs, box[2] - .5)
            if end_r <= r + 1 and end_c <= c + 1:
                continue
            covered = [(i, j) for i in range(r, end_r) for j in range(c, end_c)
                       if (i, j) != (r, c)]
            if any(table.rows[i].cells[j] is not None for i, j in covered):
                continue
            spans[f"r{r}c{c}"] = (end_r - r, end_c - c)
            for i, j in covered:
                spans[f"r{i}c{j}"] = (0, 0)
    return spans


def _is_backdrop(box, row):
    """Whether a box is painted behind two or more touching cells that fill its width."""
    x, count = box.x0, 0
    for cell in sorted(row, key=lambda b: (b.x0, b.x1)):
        if cell.width < box.width - EDGE and abs(cell.x0 - x) <= EDGE:
            x, count = cell.x1, count + 1
    return count >= 2 and abs(x - box.x1) <= EDGE


def _fill_bands(drawings, page):
    """Runs of touching coloured cells that share a top and a bottom edge."""
    area = fitz.Rect(0, 0, page.width, page.height)
    rows = []
    for item in drawings:
        fill = item.get("fill")
        if "f" not in item["type"] or not fill or min(fill) >= .995:
            continue
        box = item["rect"] & area
        if box.is_empty or box.height <= 10 or box.width <= 10:
            continue
        for row in rows:
            if abs(row[0].y0 - box.y0) <= EDGE and abs(row[0].y1 - box.y1) <= EDGE:
                row.append(box)
                break
        else:
            rows.append([box])
    bands = []
    for row in rows:
        row = [box for box in row if not _is_backdrop(box, row)]
        run = []
        for box in sorted(row, key=lambda b: (b.x0, b.x1)):
            if run and abs(box.x0 - run[-1].x0) <= EDGE and abs(box.x1 - run[-1].x1) <= EDGE:
                continue  # The same cell painted twice.
            if run and abs(box.x0 - run[-1].x1) > EDGE:
                bands.append(run)
                run = []
            run.append(box)
        bands.append(run)
    # One coloured box is a callout. Only touching cells reveal columns.
    return sorted((band for band in bands if len(band) >= 2), key=lambda b: (b[0].y0, b[0].x0))


def _edges(bands):
    xs = []
    for x in sorted(x for band in bands for box in band for x in (box.x0, box.x1)):
        if not xs or x - xs[-1] > EDGE:
            xs.append(x)
    return xs


def _column(line, xs):
    """The column that holds a whole line, or None when it crosses an edge."""
    for i, (left, right) in enumerate(zip(xs, xs[1:])):
        if left - EDGE <= line.bbox[0] < right - EDGE and line.bbox[2] <= right + EDGE + 1:
            return i
    return None


def _columns(lines, xs):
    return {c for line in lines if (c := _column(line, xs)) is not None}


def _is_title(line, xs, size):
    """A line that starts inside the first column and runs over the next ones."""
    return (_column(line, xs) is None and INSET <= line.bbox[0] - xs[0] < xs[1] - xs[0]
            and line.bbox[2] <= xs[-1] + EDGE and line.font_size >= .85 * size)


def _stretches(lines, limit):
    """Split lines wherever a blank strip across the whole width is taller than the limit."""
    group, bottom = [], None
    for line in sorted(lines, key=lambda ln: ln.bbox[1]):
        if group and line.bbox[1] - bottom > limit:
            yield group
            group, bottom = [], None
        group.append(line)
        bottom = max(line.bbox[3], bottom or line.bbox[3])
    if group:
        yield group


def _white_row(between, top, bottom, xs, size):
    """Whether the space between two bands is one white row of the same table."""
    if not between:
        return False
    if len(between) == 1 and _is_title(between[0], xs, size):
        line, = between  # A title inside the table is as close to its rows as they are.
        return line.bbox[1] - top <= 1.2 * size and bottom - line.bbox[3] <= 1.2 * size
    # A caption between two tables starts at the edge, crosses columns or is smaller.
    if any(_column(line, xs) is None or line.bbox[0] - xs[0] < INSET
           or line.font_size < .7 * size for line in between):
        return False
    limit = 2.2 * size
    y0, y1 = min(ln.bbox[1] for ln in between), max(ln.bbox[3] for ln in between)
    # Blank lines inside a cell are fine. Two tables have the blank strip at their edges.
    return y0 - top <= limit and bottom - y1 <= limit


def _outside_row(lines, edge, xs, size, limit, *, up=False):
    """Follow aligned text beyond the first or last band. Notes and captions end it."""
    taken = []
    order = sorted(lines, key=lambda ln: -ln.bbox[3] if up else ln.bbox[1])
    for line in order:
        gap = edge - line.bbox[3] if up else line.bbox[1] - edge
        if (gap > limit * size or line.font_size < .85 * size or _column(line, xs) is None
                or line.bbox[0] - xs[0] < INSET):
            break
        taken.append(line)
        edge = min(edge, line.bbox[1]) if up else max(edge, line.bbox[3])
    return taken


def _row_rules(drawings, xs):
    """Heights of the horizontal lines drawn across most of the table."""
    widths = Counter()
    for item in drawings:
        for part in item["items"]:
            if part[0] == "l" and "s" in item["type"]:
                a, b = part[1], part[2]
                flat, left, right, y = abs(a.y - b.y) < 1, min(a.x, b.x), max(a.x, b.x), a.y
            elif part[0] == "re" and part[1].height <= 2:
                box = part[1]
                flat, left, right, y = True, box.x0, box.x1, (box.y0 + box.y1) / 2
            else:
                continue
            if flat:
                widths[round(y)] += max(0, min(right, xs[-1]) - max(left, xs[0]))
    return sorted(y for y, width in widths.items() if width >= .8 * (xs[-1] - xs[0]))


def _steps(lines, xs, size):
    """Distances between consecutive lines of the same column."""
    for c in range(len(xs) - 1):
        ys = sorted(ln.bbox[3] for ln in lines if _column(ln, xs) == c)
        yield from (b - a for a, b in zip(ys, ys[1:]) if b - a > .9 * size)


@dataclass
class _Spacing:
    """What the whole table tells about the distance between its lines."""
    xs: list
    size: float
    rules: list  # heights of the lines drawn across the table
    wrap: float  # between two lines of one cell
    height: float  # of a row with a single line of text
    trusted: bool  # a coloured header alone can be taller than the rows below it


def _spare(lines, top, bottom):
    """The height of an area without the distance between its first and last line.

    Rows of equal height and wrapped cells both leave exactly one single-line row.
    """
    ys = [line.bbox[3] for line in lines]
    return bottom - top - (max(ys) - min(ys))


def _rows_in(lines, spacing, top=None, bottom=None):
    """Split the lines of any area of a table into rows, as (lines, certain) pairs.

    Used for coloured boxes, the white space between them and the text around them.
    A line drawn across the table always separates rows, and spacing decides the rest.
    """
    pieces = {}
    for line in lines:
        pieces.setdefault(bisect_right(spacing.rules, _middle(line)), []).append(line)
    result = []
    near = 1.5 * spacing.size
    for key, piece in sorted(pieces.items()):
        # A rule bounds the piece when it is inside the area or, without an edge, close.
        first, last = top, bottom
        if key and spacing.rules[key - 1] >= (min(ln.bbox[1] for ln in piece) - near if top is None else top):
            first = spacing.rules[key - 1]
        if key < len(spacing.rules) and spacing.rules[key] <= (
                max(ln.bbox[3] for ln in piece) + near if bottom is None else bottom):
            last = spacing.rules[key]
        result.extend(_spaced_rows(piece, spacing, first, last))
    return result


def _spaced_rows(lines, spacing, top, bottom):
    xs, size, wrap, height = spacing.xs, spacing.size, spacing.wrap, spacing.height
    trusted = spacing.trusted
    if None not in (top, bottom) and (spare := _spare(lines, top, bottom)) >= size:
        height, trusted = min(height, spare), True
    slack = .15 * size
    # Rows start further apart than the lines of a cell, or as far as whole rows do.
    limit = (wrap + height) / 2 if height > wrap + slack else height - slack
    if not trusted:
        limit = min(limit, wrap + .25 * size)
    baselines = list(_baselines(lines))
    rows = [list(baselines[0])]
    for before, line in zip(baselines, baselines[1:]):
        step = line[0].bbox[3] - before[0].bbox[3]
        if step >= limit:
            rows.append([])
        rows[-1].extend(line)
    steps = [min(ln.bbox[3] for ln in row) - max(ln.bbox[3] for ln in before)
             for before, row in zip(rows, rows[1:])]
    usual = [height, *(step for step, row in zip(steps, rows[1:]) if {0} < _columns(row, xs))]
    result = [rows[0]]
    for before, row, step in zip(rows, rows[1:], steps):
        columns = _columns(row, xs)
        titled = any(len(part) == 1 and _is_title(part[0], xs, size) for part in (before, row))
        # A blank line inside a cell leaves the first column empty at an unusual distance.
        # One other column alone is a row only when no line spacing is that large.
        if titled or {0} < columns or (
                (columns == {0} or len(columns) >= 2 or step > 1.7 * size)
                and any(abs(step - u) <= slack for u in usual)):
            result.append(row)
        else:
            result[-1].extend(row)
    if len(result) > 1 or len(baselines) == 1:
        return [(row, True) for row in result]
    if _even_rows(baselines, spacing, height, trusted):
        rows = []
        for line in baselines:
            if rows and len(columns := _columns(line, xs)) < 2 and columns != {0}:
                rows[-1].extend(line)
            else:
                rows.append(list(line))
        return [(row, False) for row in rows]
    return [(lines, True)]


def _even_rows(baselines, spacing, height, trusted):
    """Whether evenly spaced lines without other evidence are rows, not one wrapped row."""
    steps = [b[0].bbox[3] - a[0].bbox[3] for a, b in zip(baselines, baselines[1:])]
    if max(steps) - min(steps) > .25 * spacing.size:
        return False
    count, step = len(baselines), mean(steps)
    filled = [_columns(line, spacing.xs) for line in baselines]
    later = [line.text.lstrip()[:1] for row in baselines[1:] for line in row]
    if 2 * sum(ch.islower() for ch in later) > len(later):
        return False  # Most lines continue a sentence.
    if trusted:
        return (count >= 3 and all(len(c) == len(spacing.xs) - 1 for c in filled)
                and step >= 1.45 * spacing.size and height < 1.6 * step)
    if sum(len(c) >= 2 for c in filled) < .6 * count:
        return False
    numeric = any(all(c in found for found in filled) and not any(
        ch.isalpha() for row in baselines for line in row if _column(line, spacing.xs) == c
        for ch in line.text) for c in range(1, len(spacing.xs) - 1))
    return count >= 4 or numeric or height < 1.6 * step


def _shaded_spans(rows, bands, grid, xs, lines, size):
    spans = {}
    for r, band in enumerate(bands):
        own = [ln for ln in lines if rows[r][0] <= _middle(ln) < rows[r][1]]
        if len(own) == 1 and _is_title(own[0], xs, size):
            spans[f"r{r}c0"] = (1, len(xs) - 1)
            spans.update({f"r{r}c{c}": (0, 0) for c in range(1, len(xs) - 1)})
            continue
        if not band:
            continue
        for box in band:
            cols = [c for c, (a, b) in enumerate(zip(xs, xs[1:]))
                    if box.x0 - EDGE <= a and b <= box.x1 + EDGE]
            if len(cols) > 1 and not any(grid[r][c] for c in cols[1:]):
                spans[f"r{r}c{cols[0]}"] = (1, len(cols))
                spans.update({f"r{r}c{c}": (0, 0) for c in cols[1:]})
        if r == 0 or bands[r - 1]:
            continue
        # A cell left white inside a coloured row can belong to the white row above it.
        for c, (a, b) in enumerate(zip(xs, xs[1:])):
            middle = (a + b) / 2
            if any(box.x0 <= middle <= box.x1 for box in band) or not grid[r - 1][c]:
                continue
            own = [ln for ln in lines if _column(ln, xs) == c]
            above = [ln.bbox[3] for ln in own if rows[r - 1][0] <= _middle(ln) < rows[r - 1][1]]
            below = [ln.bbox[1] for ln in own if rows[r][0] <= _middle(ln) < rows[r][1]]
            if below and min(below) - max(above, default=0) > .5 * size:
                continue
            if below and all(_starts_level(lines, xs, c, rows[i], size) for i in (r - 1, r)):
                continue  # Each row has its own label, even when the rows are close.
            grid[r - 1][c] = "\n".join(filter(None, (grid[r - 1][c], grid[r][c])))
            grid[r][c] = ""
            spans[f"r{r - 1}c{c}"] = (2, 1)
            spans[f"r{r}c{c}"] = (0, 0)
    return spans


def _starts_level(lines, xs, column, row, size):
    """Whether a cell starts at the same height as another cell of its row."""
    tops = {}
    for line in lines:
        if row[0] <= _middle(line) < row[1]:
            c = _column(line, xs)
            tops[c] = min(line.bbox[1], tops.get(c, line.bbox[1]))
    return column in tops and any(abs(top - tops[column]) <= .2 * size
                                  for c, top in tops.items() if c not in (column, None))


def _middle(line):
    return (line.bbox[1] + line.bbox[3]) / 2


def _has_column_rules(drawings, xs, top, bottom):
    """Drawn vertical lines inside the grid describe it better than its colours."""
    pieces = {}

    def vertical(x, y0, y1):
        y0, y1 = max(top, min(y0, y1)), min(bottom, max(y0, y1))
        edge = next((edge for edge in xs[1:-1] if abs(x - edge) <= EDGE), None)
        if edge is None or y1 <= y0:
            return False
        # Borders drawn cell by cell count together when they cover most of the edge.
        pieces.setdefault(edge, set()).add((round(y0), round(y1)))
        covered, end = 0, top
        for a, b in sorted(pieces[edge]):
            covered += max(0, b - max(a, end))
            end = max(end, b)
        return y1 - y0 > 10 or covered >= .6 * (bottom - top)

    for item in drawings:
        for part in item["items"]:
            if part[0] == "l" and "s" in item["type"]:
                a, b = part[1], part[2]
                if abs(a.x - b.x) < 1 and vertical(a.x, a.y, b.y):
                    return True
            elif part[0] == "re":
                box = part[1]
                if "s" in item["type"]:
                    if any(vertical(x, box.y0, box.y1) for x in (box.x0, box.x1)):
                        return True
                elif box.width <= 2 and vertical(box.x0, box.y0, box.y1):
                    return True
    return False


def _fits_text(members, lines, xs, rows, size):
    """Whether the columns of the coloured boxes are the columns of the text.

    A header can be coloured across several columns, or leave its first cell white. Then
    the text shows it in row after row: values side by side in one column, or a short
    label beside the row. The other detectors read such a table without its colours.
    """
    own = {id(line) for line in members}
    beside = {False: [], True: []}
    for line in lines:
        if id(line) not in own and rows[0][0] <= _middle(line) < rows[-1][1]:
            beside[line.bbox[0] >= xs[-1] - EDGE].append(line)
    glued = Counter()
    labelled = Counter()
    filled = 0
    for top, bottom in rows:
        row = [ln for ln in members if top <= _middle(ln) < bottom]
        if not row:
            continue
        filled += 1
        crowded = set()
        for baseline in _baselines(row):
            runs = [ln for ln in baseline if any(ch.isalnum() for ch in ln.text)]
            crowded |= {_column(b, xs) for a, b in zip(runs, runs[1:])
                        if _column(a, xs) == _column(b, xs) and b.bbox[0] - a.bbox[2] >= size}
        glued.update(crowded - {None})
        heights = [ln.bbox[3] for ln in row]
        for side, texts in beside.items():
            labelled[side] += any(abs(ln.bbox[3] - y) <= .2 * size for ln in texts for y in heights)
    if any(count >= 2 and 2 * count >= filled - 1 for count in glued.values()):
        return False
    # Another column of the page can stand beside the table too. Its lines are closer than
    # the rows, so they are not level with them. Beside very close rows they are only longer.
    close = rows[-1][1] - rows[0][0] < 1.5 * size * len(rows)
    for side, texts in beside.items():
        short = sum(not close or len(ln.text.split()) <= 4 for ln in texts)
        level = sum(any(abs(ln.bbox[3] - m.bbox[3]) <= .2 * size for m in members) for ln in texts)
        if labelled[side] >= max(2, .6 * (filled - 1)) and min(short, level) >= .8 * len(texts):
            return False
    return True


def _shaded(drawings, page, lines):
    """Tables drawn only with background colour, usually on every other row."""
    pending = _fill_bands(drawings, page)
    while pending:
        group = [pending.pop(0)]
        xs = _edges(group)
        rows = [(group[0][0].y0, group[0][0].y1)]
        bands = [group[0]]
        inside = [ln for ln in lines if rows[0][0] <= _middle(ln) < rows[0][1]
                  and xs[0] - EDGE <= ln.bbox[0] <= xs[-1]]
        if not inside:
            continue
        size = Counter(round(ln.font_size, 1) for ln in inside).most_common(1)[0][0]
        for band in list(pending):
            shared = _edges([band])
            if sum(any(abs(x - y) <= EDGE for y in xs) for x in shared) < 2:
                continue
            top, bottom = rows[-1][1], band[0].y0
            if bottom < top - EDGE:
                continue
            merged = _edges(group + [band])
            between = [ln for ln in lines if top <= _middle(ln) < bottom
                       and ln.bbox[2] > merged[0] and ln.bbox[0] < merged[-1]]
            if bottom - top > size and not _white_row(between, top, bottom, merged, size):
                break
            if bottom - top > size:
                rows.append((top, bottom))
                bands.append(None)
            rows.append((max(top, bottom) if bottom - top > size else top, band[0].y1))
            bands.append(band)
            group.append(band)
            pending.remove(band)
            xs = merged
        near = [ln for ln in lines if ln.bbox[2] > xs[0] and ln.bbox[0] < xs[-1]]
        # The next table starts at a band across columns. Inside one column it is a highlight.
        later = min((band[0].y0 for band in pending if band[0].y0 >= rows[-1][1]
                     and band[-1].x1 > xs[0] and band[0].x0 < xs[-1]
                     and not any(left - EDGE <= band[0].x0 and band[-1].x1 <= right + EDGE
                                 for left, right in zip(xs, xs[1:]))), default=page.height)
        single = len(group) == 1
        table = [ln for ln in near if rows[0][0] <= _middle(ln) < rows[-1][1]]
        above = _outside_row(
            [ln for ln in near if _middle(ln) < rows[0][0]], rows[0][0], xs, size, 1.6, up=True)
        below = _outside_row([ln for ln in near if rows[-1][1] <= _middle(ln) < later],
                             rows[-1][1], xs, size, 3.2)
        # Text far below that fills one column is a note, not a sparse last row.
        areas = list(_stretches(below, (.9 if single else 1.6) * size))
        while areas and len(_columns(areas[-1], xs)) < 2:
            areas.pop()
        below = [ln for area in areas for ln in area]
        if len(_columns(above, xs)) < 2:
            above = []
        spare = [height for top, bottom in rows
                 if (own := [ln for ln in table if top <= _middle(ln) < bottom])
                 and (height := _spare(own, top, bottom)) >= size]
        spacing = _Spacing(xs, size, _row_rules(drawings, xs), _wrap(above + table + below, xs, size),
                           median_low(spare) if spare else 1.7 * size, not single)
        areas = [([ln for ln in table if top <= _middle(ln) < bottom], top, bottom, band)
                 for (top, bottom), band in zip(rows, bands)]
        if above:
            areas.insert(0, (above, None, rows[0][0], None))
        if below:
            areas.append((below, rows[-1][1], None, None))
        start, end = rows[0][0], rows[-1][1]
        rows, bands, certain = [], [], not single
        for own, top, bottom, band in areas:
            parts = _rows_in(own, spacing, top, bottom) if own else [([], True)]
            if own is below:
                while len(parts) > 1 and len(_columns(parts[-1][0], xs)) < 2:
                    parts.pop()  # Text below the closing line of the table.
            certain = certain and all(sure for _, sure in parts)
            for i, (part, _) in enumerate(parts):
                rows.append(top if top is not None and i == 0 else min(ln.bbox[1] for ln in part))
                bands.append(band)
        if above:
            rows[0] = start = rows[0] - 2
        if below:
            end = max(ln.bbox[3] for part, _ in parts for ln in part) + 2
        rows = list(zip(rows, [*rows[1:], end]))
        bounds = (xs[0], rows[0][0], xs[-1], rows[-1][1])
        members = [ln for ln in lines if bounds[1] <= _middle(ln) < bounds[3]
                   and xs[0] - EDGE <= ln.bbox[0] < xs[-1]]
        grid = _grid_from_lines(members, xs[:-1], [top for top, _ in rows])
        if sum(sum(map(bool, row)) >= 2 for row in grid) < 2:
            continue
        if _has_column_rules(drawings, xs, bounds[1], bounds[3]):
            continue
        if not _fits_text(members, lines, xs, rows, size):
            continue
        spans = _shaded_spans(rows, bands, grid, xs, members, size)
        yield members, bounds, grid, spans, not certain


_LABELS = re.compile(rf"(\S*?)([{SUPERSCRIPTS}]+)(?=\s|$|[^\w\s])")


def _raise_labels(table, grid, members):
    """Raise the labels of the page lines inside the cells that the extractor returned.

    It writes a label as an ordinary character, sometimes on a line of its own or over
    the border in the next cell. A label without a clear place stays as it is.
    """
    for line in members:
        for match in _LABELS.finditer(line.text):
            word = match[1]
            if not line.text[:match.end(1)].strip():
                # The label opens this run of text, but can touch the word of the cell before.
                word = next((ln.text.split()[-1] for ln in members if ln is not line
                             and abs(ln.bbox[2] - line.bbox[0]) <= .15 * ln.font_size
                             and ln.bbox[1] <= _middle(line) <= ln.bbox[3]), "")
            word, label = re.escape(plain(word)), re.escape(plain(match[2]))
            for r, row in enumerate(table.rows):
                cells = [c for c, box in enumerate(row.cells) if box
                         and box[1] <= _middle(line) <= box[3]
                         and box[0] - EDGE <= line.bbox[2] and line.bbox[0] <= box[2] + EDGE]
                if cells and _raise_in(grid[r], cells, word, label, match[2]):
                    break


def _raise_in(row, cells, word, label, mark):
    def replace(c, pattern, text):
        found = list(re.finditer(pattern, plain(row[c] or "")))
        if len(found) != 1:
            return False
        a, b = found[0].span()
        row[c] = (row[c][:a] + text(found[0]) + row[c][b:]).strip()
        return True

    if any(replace(c, rf"(?<!\S)({word})\s*{label}(?!\w)", lambda m: m[1] + mark) for c in cells):
        return True
    if not word:
        return False
    for c, following in zip(cells, [*cells[1:], None]):
        # The label comes first when the extractor sorts it above its word.
        if replace(c, rf"^{label}\s+({word})(?!\S)", lambda m: m[1] + mark):
            return True
        if (following is not None and re.search(rf"(?<!\S){word}$", plain(row[c] or ""))
                and replace(following, rf"^{label}(?=\s|[A-Z]|$)\s*", lambda m: "")):
            row[c] += mark
            return True
    return False


def _ruled(source, drawings, lines):
    if not lines or not drawings:
        return
    for table in source.find_tables(strategy="lines").tables:
        if table.row_count < 2 or table.col_count < 2:
            continue
        bounds = tuple(table.bbox)
        members = [line for line in lines if _inside(line, bounds)]
        if len(members) < 2:
            continue
        xs = sorted({cell[0] for cell in table.cells if cell})
        ys = sorted({cell[1] for cell in table.cells if cell})
        try:
            grid = table.extract()
        except (ValueError, IndexError, TypeError):
            grid = []
        # The extractor returns raised labels as ordinary characters.
        original = Counter(c for line in members for c in plain(line.text) if not c.isspace())
        extracted = Counter(c for row in grid for value in row for c in plain(value or "")
                            if not c.isspace())
        if (original == extracted and len(grid) == len(ys)
                and all(len(row) == len(xs) for row in grid)):
            _raise_labels(table, grid, members)
            exact = True
        elif xs and ys:
            grid = _grid_from_lines(members, xs, ys)
            exact = False
        else:
            continue
        if not _has_column_rules(drawings, [*xs, bounds[2]], bounds[1], bounds[3]):
            # Highlighted words in a code listing leave coloured boxes in few rows.
            full = [sum(bool((value or "").strip()) for value in row) for row in grid]
            shared = sum(n >= 2 for n in full)
            if 2 * shared < len(full) or (2 * shared == len(full) and full[0] < len(xs)):
                continue
        yield members, bounds, grid, _spans(table, xs, ys) if exact else {}, not exact


def _filled(grid, spans):
    """How many cells of each row hold text, counting a merged cell in all of its rows."""
    counts = [sum(bool((value or "").strip()) for value in row) for row in grid]
    for key, (height, _) in spans.items():
        r = int(key[1:key.index("c")])
        for i in range(r + 1, r + height):
            counts[i] += 1
    return counts


def _prefer_ruled(shaded, ruled):
    """The extractor's reading of a coloured table, when it is complete and shows more.

    It reads character by character and knows merged cells, but it takes one coloured box
    behind several rows for one row. So it must not lose a row or a column. Only beside a
    cell merged over rows its row count wins: the text of that cell misleads the colours.
    """
    members, _, grid, spans, _ = shaded
    lines = {id(line) for line in members}
    counts = _filled(grid, spans)
    for candidate in ruled:
        theirs, _, cells, merged, estimated = candidate
        if estimated or len(cells[0]) != len(grid[0]) or {id(line) for line in theirs} != lines:
            continue
        found = _filled(cells, merged)
        tall = any(height > 1 for height, _ in merged.values())
        # A row with one value is real when all of its cells are drawn, even in white.
        drawn = all(value is not None or merged.get(f"r{r}c{c}") == (0, 0)
                    for r, row in enumerate(cells) for c, value in enumerate(row))
        if (not tall and sum(n >= 2 for n in found) < sum(n >= 2 for n in counts)
                or not drawn and sum(n == 1 for n in found) > sum(n == 1 for n in counts)):
            continue
        same = [["".join(plain(value or "").split()) for value in row] for row in cells] == [
            ["".join(plain(value or "").split()) for value in row] for row in grid]
        if not same or (merged and not spans):
            return candidate
    return shaded


def _wrap(lines, xs, size):
    """Line spacing inside a cell. Lines further apart than this belong to rows."""
    return min(min(_steps(lines, xs, size), default=1.2 * size), 1.7 * size)


def _baselines(lines):
    row = []
    for line in sorted(lines, key=lambda ln: ln.bbox[3]):
        if row and line.bbox[3] - row[0].bbox[3] > .45 * row[0].font_size:
            yield sorted(row, key=lambda ln: ln.bbox[0])
            row = []
        row.append(line)
    if row:
        yield sorted(row, key=lambda ln: ln.bbox[0])


def _matches(first, row, size):
    # Allow both left-aligned text and right-aligned numeric columns.
    return len(first) == len(row) and all(
        min(abs(a.bbox[i] - b.bbox[i]) for i in (0, 2)) <= size
        for a, b in zip(first, row)
    )


def _borderless_grid(run, size):
    first = run[0]
    grid = []
    for i, row in enumerate(run):
        if len(row) == len(first):
            grid.append([line.text.strip() for line in row])
            continue
        # A close continuation belongs in the preceding cell. At normal row
        # spacing leave holes for missing values rather than shifting columns.
        if row[0].bbox[3] - run[i - 1][0].bbox[3] > 1.4 * size:
            grid.append([""] * len(first))
        for line in row:
            col = min(range(len(first)), key=lambda j: abs(first[j].bbox[0] - line.bbox[0]))
            grid[-1][col] = (grid[-1][col] + "\n" + line.text.strip()).strip()
    return grid


def _borderless(lines):
    rows = list(_baselines(lines))
    i = 0
    while i < len(rows):
        first = rows[i]
        i += 1
        size = max(first[0].font_size, 1)
        if len(first) < 2 or any(b.bbox[0] - a.bbox[2] < size for a, b in zip(first, first[1:])):
            continue
        run = [first]
        last = i
        matches = 1
        last_full = first
        for j in range(i, len(rows)):
            row = rows[j]
            if row[0].bbox[3] - run[-1][0].bbox[3] > 3.2 * size:
                break
            if _matches(first, row, size):
                matches += 1
                last_full = row
                last = j + 1
            elif len(row) >= len(first) or not all(
                any(abs(line.bbox[0] - col.bbox[0]) <= size for col in first) for line in row
            ):
                break
            elif (matches >= 2 and len(row) >= 2 and j == last
                  and row[0].bbox[3] - run[-1][0].bbox[3] > 1.4 * size):
                # Multiple aligned cells support a trailing sparse row.
                # A single line could just be a caption beneath the table.
                last = j + 1
            run.append(row)
        # Two aligned lines alone are weak evidence. Accept a short grid
        # when a text header is followed by numeric data in the same columns.
        if matches < 2:
            continue
        run = run[:last - i + 1]
        if matches == 2 and not (
            all(any(c.isalpha() for c in cell.text) for cell in first)
            and any(any(c.isdigit() for c in cell.text) for cell in last_full[1:])
        ):
            continue
        members = [line for row in run for line in row]
        # Avoid mistaking two columns of continuous prose for a data grid.
        if len(first) == 2 and not any(
            all(len(row[col].text.split()) <= 4 for row in run if len(row) == 2)
            for col in (0, 1)
        ):
            continue
        if any(line.monospace for line in members):
            continue
        yield members, PDFBlock(members).bbox, _borderless_grid(run, size), {}, matches != len(run)
        i = last


def group_tables(source, page):
    lines = [line for block in page.blocks if block.kind == "body" for line in block.lines]
    owners = {}
    tables = []

    def register(members, bounds, cells, spans, estimated):
        if any(id(line) in owners for line in members):
            return
        # Boxes around code, notes and figures also look like a grid, but no two of
        # their cells share a row.
        if not any(sum(bool((value or "").strip()) for value in row) >= 2 for row in cells or ()):
            return
        table = PDFBlock(members, "table", bounds, cells, spans, estimated)
        if cells:
            table.clean_text = "\n".join("\t".join(value or "" for value in row) for row in cells)
        for line in members:
            owners[id(line)] = len(tables)
        tables.append(table)

    drawings, ruled = [], []
    # Malformed vector paths must not prevent reading the rest of a page.
    try:
        drawings = source.get_drawings() if lines else []
        for candidate in _ruled(source, drawings, lines):
            ruled.append(candidate)
    except Exception:
        logging.getLogger(__name__).warning("Grid detection failed on page %s", page.page_number)
    try:
        for candidate in _shaded(drawings, page, lines):
            register(*_prefer_ruled(candidate, ruled))
    except Exception:
        logging.getLogger(__name__).warning("Colour detection failed on page %s", page.page_number)
    for candidate in ruled:
        register(*candidate)
    for candidate in _borderless(line for line in lines if id(line) not in owners):
        register(*candidate)
    if not owners:
        return
    result = []
    emitted = set()
    for block in page.blocks:
        if not any(id(line) in owners for line in block.lines):
            result.append(block)
            continue
        for key, group in groupby(block.lines, lambda line: owners.get(id(line))):
            if key is None:
                result.append(PDFBlock(list(group)))
            elif key not in emitted:
                result.append(tables[key])
                emitted.add(key)
    page.blocks = result
