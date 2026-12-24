"""Group local PDF geometry before paragraph cleanup, without model calls."""
from bisect import bisect_right
from collections import Counter
from itertools import groupby
import logging

from .pdf_structure import PDFBlock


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


def _ruled(source, lines):
    if not lines or not source.get_drawings():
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
        original = Counter(c for line in members for c in line.text if not c.isspace())
        extracted = Counter(c for row in grid for value in row for c in value or "" if not c.isspace())
        if (original == extracted and len(grid) == len(ys)
                and all(len(row) == len(xs) for row in grid)):
            yield members, bounds, grid, _spans(table, xs, ys), False
        elif xs and ys:
            yield members, bounds, _grid_from_lines(members, xs, ys), {}, True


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
        table = PDFBlock(members, "table", bounds, cells, spans, estimated)
        if cells:
            table.clean_text = "\n".join("\t".join(value or "" for value in row) for row in cells)
        for line in members:
            owners[id(line)] = len(tables)
        tables.append(table)

    try:
        for candidate in _ruled(source, lines):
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
