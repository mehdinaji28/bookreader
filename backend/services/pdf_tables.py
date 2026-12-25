"""Group local PDF geometry before paragraph cleanup, without model calls."""
from bisect import bisect_right
from collections import Counter
from itertools import groupby
import logging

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


def _one_line_height(bands, lines, xs):
    """The height that a coloured row has, or would have, with a single line of text."""
    heights = []
    for band in bands:
        own = [ln for ln in lines if band[0].y0 <= _middle(ln) < band[0].y1 and _column(ln, xs) is not None]
        if own:
            ys = [ln.bbox[3] for ln in own]
            heights.append(band[0].y1 - band[0].y0 - (max(ys) - min(ys)))
    return min(heights, default=0)


def _split_white(part, xs, size, rules, wrap, height):
    """Split the lines of a white area into table rows.

    Evidence, strongest first: a rule across the table, a blank strip larger than the
    line spacing inside cells, and lines that are as far apart as whole coloured rows.
    A new row must fill the first column and one more, so a wrapped cell stays together.
    """
    lines = sorted(part, key=lambda ln: ln.bbox[3])
    ruled = {}
    for line in lines:
        ruled.setdefault(bisect_right(rules, _middle(line)), []).append(line)
    if len(ruled) > 1:
        return [ruled[key] for key in sorted(ruled)]

    def starts_row(group):
        columns = {_column(ln, xs) for ln in group}
        return len(columns) >= 2 and _column(min(lines, key=lambda ln: ln.bbox[0]), xs) in columns

    baselines = list(_baselines(lines))
    groups = [list(baselines[0])]
    for before, row in zip(baselines, baselines[1:]):
        if row[0].bbox[3] - before[0].bbox[3] >= wrap + .25 * size:
            groups.append([])
        groups[-1].extend(row)
    rows = [groups[0]]
    for group in groups[1:]:
        if starts_row(group) and starts_row(rows[-1]):
            rows.append(group)
        else:
            rows[-1].extend(group)
    result = []
    for row in rows:
        inner = list(_baselines(row))
        steps = [b[0].bbox[3] - a[0].bbox[3] for a, b in zip(inner, inner[1:])]
        full = len(inner) >= 3 and all(_filled(line, xs) == len(xs) - 1 for line in inner)
        if steps and (full or (all(abs(step - height) <= .15 * size for step in steps)
                               and all(map(starts_row, inner)))):
            result.extend(inner)
        else:
            result.append(row)
    return result


def _filled(lines, xs):
    return len({_column(line, xs) for line in lines})


def _shaded_spans(rows, bands, grid, xs, lines, size):
    spans = {}
    for r, band in enumerate(bands):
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


def _shaded(drawings, page, lines):
    """Tables drawn only with background colour, usually on every other row."""
    pending = _fill_bands(drawings, page)
    while pending:
        group = [pending.pop(0)]
        xs = _edges(group)
        rows = [(group[0][0].y0, group[0][0].y1)]
        bands = [group[0]]
        gaps = []  # White areas between two bands, which can hold several rows.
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
                gaps.append(len(rows))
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
        rules = _row_rules(drawings, xs)
        height = _one_line_height(group, table, xs)
        for i in reversed(gaps):
            top, bottom = rows[i]
            own = [ln for ln in table if top <= _middle(ln) < bottom]
            split = _split_white(own, xs, size, rules, _wrap(table, xs, size), height)
            tops = [top, *(min(ln.bbox[1] for ln in part) for part in split[1:]), bottom]
            rows[i:i + 1] = zip(tops, tops[1:])
            bands[i:i + 1] = [None] * len(split)
        above = _outside_row([ln for ln in near if _middle(ln) < rows[0][0]],
                             rows[0][0], xs, size, 1.6, up=True)
        if not single and _filled(above, xs) >= 2:
            split = _split_white(above, xs, size, rules, _wrap(table + above, xs, size), height)
            tops = [min(ln.bbox[1] for ln in part) for part in split]
            rows[:0] = zip([tops[0] - 2, *tops[1:]], [*tops[1:], rows[0][0]])
            bands[:0] = [None] * len(split)
        below = _outside_row([ln for ln in near if rows[-1][1] <= _middle(ln) < later],
                             rows[-1][1], xs, size, 3.2)
        parts = [below] if below else []
        if not single and below:
            # Text far below that fills one column is a note, not a sparse last row.
            areas = list(_stretches(below, 1.6 * size))
            while len(areas) > 1 and _filled(areas[-1], xs) < 2:
                below = [ln for area in areas[:-1] for ln in area]
                areas.pop()
            parts = _split_white(below, xs, size, rules, _wrap(table + below, xs, size), height)
        elif below:
            # Only the header is coloured: blank strips are the remaining evidence.
            parts = list(_stretches(below, .9 * size))
            if len(parts) == 1:
                parts = list(_baselines(below))
            while parts and _filled(parts[-1], xs) < 2:
                parts.pop()
        for i, part in enumerate(parts):
            if not single and _filled(part, xs) < 2:
                break
            if _filled(part, xs) >= 1:
                end = (parts[i + 1][0].bbox[1] if i + 1 < len(parts)
                       else max(ln.bbox[3] for ln in part) + 2)
                rows.append((rows[-1][1], end))
                bands.append(None)
        bounds = (xs[0], rows[0][0], xs[-1], rows[-1][1])
        members = [ln for ln in lines if bounds[1] <= _middle(ln) < bounds[3]
                   and xs[0] - EDGE <= ln.bbox[0] < xs[-1]]
        grid = _grid_from_lines(members, xs[:-1], [top for top, _ in rows])
        if sum(sum(map(bool, row)) >= 2 for row in grid) < 2:
            continue
        if _has_column_rules(drawings, xs, bounds[1], bounds[3]):
            continue
        spans = _shaded_spans(rows, bands, grid, xs, members, size)
        yield members, bounds, grid, spans, single


def _raise_labels(table, grid, members):
    """Copy raised labels from the page lines into the extracted cells."""
    if not any(c in SUPERSCRIPTS for line in members for c in line.text):
        return True
    for r, row in enumerate(table.rows):
        for c, box in enumerate(row.cells):
            own = [ln for ln in members if box and _inside(ln, box)]
            text = "\n".join(ln.text.strip() for group in _baselines(own) for ln in group)
            if any(ch in SUPERSCRIPTS for ch in text):
                if "".join(plain(text).split()) != "".join(plain(grid[r][c] or "").split()):
                    return False
                grid[r][c] = text
    return True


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
                and all(len(row) == len(xs) for row in grid)
                and _raise_labels(table, grid, members)):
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


def _wrap(lines, xs, size):
    """Line spacing inside a cell. Lines further apart than this belong to rows."""
    return min(min(_steps(lines, xs, size), default=size), 1.7 * size)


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

    try:
        drawings = source.get_drawings() if lines else []
        for candidate in _shaded(drawings, page, lines):
            register(*candidate)
        for candidate in _ruled(source, drawings, lines):
            register(*candidate)
    except Exception:
        # Malformed vector paths must not prevent reading the rest of a page.
        logging.getLogger(__name__).warning("Grid detection failed on page %s", page.page_number)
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
