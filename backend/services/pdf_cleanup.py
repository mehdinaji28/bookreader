"""Conservative cleanup rules for extracted PDF text."""
import re
from collections import Counter
from itertools import groupby

from .pdf_structure import PDFPage, PDFBlock

# Match a margin by edge, relative baseline, type size and normalized text.
Margin = tuple[str, int, int, str]
Profile = frozenset[tuple[int, Margin]]
NUMBER = re.compile(r"[-–— ]*(\d{1,9})[-–— ]*")
PAGE_LABEL = re.compile(r"page\s+(\d{1,9})", re.IGNORECASE)
LEADING_NUMBER = re.compile(r"^(\d+)\s*[|–—-]\s+")
TRAILING_NUMBER = re.compile(r"(?:\s+page\s+|\s+[|–—-]\s*)(\d+)$")


def _margin_key(line, page: PDFPage, edge: str, baseline: int) -> Margin | None:
    text = line.text.casefold().strip()
    if not text or len(text) > 120:
        return None
    if match := NUMBER.fullmatch(text) or PAGE_LABEL.fullmatch(text):
        # A folio tracks the physical page, possibly with an offset for
        # front matter. Keep separate columns on the same baseline distinct.
        center = (line.bbox[0] + line.bbox[2]) / 2
        column = round(center / page.width * 10)
        offset = int(match[1]) - page.page_number
        edge += "_number"
        text = f"column={column},offset={offset}"
    elif re.search(r"\d", text):
        # Whitespace alone can separate a column value or chapter number.
        # Require a printed separator or page label before comparing offsets.
        if not (LEADING_NUMBER.search(text) or TRAILING_NUMBER.search(text)):
            return None
        edge += "_mixed"

        def folio(match):
            return f" #{int(match[1]) - page.page_number} "

        text = TRAILING_NUMBER.sub(folio, text)
        text = LEADING_NUMBER.sub(folio, text)
    return edge, baseline, round(line.font_size), " ".join(text.split())


def _margin_keys(page, profile: Profile | None = None):
    keys, rows = {}, {}
    body_sizes = Counter()
    for block in page.blocks:
        for line in block.lines:
            _, top, _, bottom = line.bbox
            if bottom <= .1 * page.height:
                edge = "header"
            elif top >= .9 * page.height:
                edge = "footer"
            else:
                body_sizes[round(line.font_size, 1)] += len(line.text.strip())
                continue
            # Even protected labels count when locating interior table cells.
            baseline = round(bottom / page.height * 100)
            rows.setdefault(baseline, []).append(line)
            key = _margin_key(line, page, edge, baseline)
            if key:
                keys[line] = key
    # A value between other cells can be a sequential table column.
    for row in rows.values():
        if len(row) >= 3:
            for line in sorted(row, key=lambda cell: cell.bbox[0])[1:-1]:
                keys.pop(line, None)

    # Exclude prominent numeric titles before counting recurring patterns.
    body_size = body_sizes.most_common(1)[0][0] if body_sizes else None
    for line, key in list(keys.items()):
        if key[0].endswith(("_number", "_mixed")) and (
            line.is_bold or (body_size and line.font_size >= 1.2 * body_size)
        ):
            del keys[line]
    if profile is None:
        return keys

    # Compare only candidates that actually recur. An unrelated value on
    # one page must not disqualify an otherwise consistent page number.
    parity = 1 if page.page_number % 2 else 2
    matches = {line: key for line, key in keys.items()
               if (0, key) in profile or (parity, key) in profile}
    folios = _select_folios(page, matches, rows)
    for row in rows.values():
        # A retained number and its label belong together, including when
        # the number changes irregularly and never matched the profile.
        if any(line not in folios and NUMBER.fullmatch(line.text.strip()) for line in row):
            for line in row:
                if line not in folios:
                    matches.pop(line, None)
    return {line: key for line, key in matches.items()
            if line in folios or not key[0].endswith(("_number", "_mixed"))}


def _select_folios(page, matches, rows):
    """Prefer explicit pagination and isolated edge positions. Abstain on ties."""
    numbers = {}
    explicit = set()
    for line, key in matches.items():
        if not key[0].endswith("_number"):
            continue
        text = line.text.strip()
        label = PAGE_LABEL.fullmatch(text)
        numbers[line] = int((label or NUMBER.fullmatch(text))[1])
        if label:
            explicit.add(numbers[line])
    if explicit:
        if len(explicit) != 1:
            return set()
        return {line for line, number in numbers.items() if number in explicit}

    candidates = []
    for line, number in numbers.items():
        x0, y0, x1, y1 = line.bbox
        x = (x0 + x1) / (2 * page.width)
        y = (y0 + y1) / (2 * page.height)
        outer_band = min(y, 1 - y) <= .06
        outer_column = min(x, 1 - x) <= .12
        # A two-cell row with a text label is likely data. Only trust a
        # corner number that also agrees with the physical page.
        row = rows[matches[line][1]]
        if len(row) == 2 and any(not re.search(r"\d", cell.text) for cell in row):
            if not (outer_band and outer_column and number == page.page_number):
                continue
        if outer_band or outer_column:
            candidates.append(line)
    if not numbers:
        candidates = [line for line, key in matches.items() if key[0].endswith("_mixed")]
    return set(candidates) if len(candidates) == 1 else set()


def collect_profile(pages) -> Profile:
    counts, totals = Counter(), Counter()
    for page in pages:
        keys = set(_margin_keys(page).values())
        for group in (0, 1 if page.page_number % 2 else 2):
            totals[group] += 1
            counts.update((group, key) for key in keys if key)
    return frozenset((group, key) for (group, key), n in counts.items()
                     if n >= 3 and n >= .6 * totals[group])


def remove_margins(page: PDFPage, profile: Profile) -> None:
    if not profile:
        return
    keys = _margin_keys(page, profile)
    blocks = []
    for block in page.blocks:
        body = []
        for line in block.lines:
            key = keys.get(line)
            if key:
                if body:
                    blocks.append(PDFBlock(body))
                    body = []
                kind = "page_number" if key[0].endswith("_number") else key[0].removesuffix("_mixed")
                margin = PDFBlock([line], kind)
                margin.clean_text = ""
                blocks.append(margin)
            else:
                body.append(line)
        if body:
            blocks.append(PDFBlock(body))
    page.blocks = blocks


def _aligned_cells(lines):
    """Mark horizontally separated runs sharing a baseline, even across blocks."""
    cells = set()
    ordered = sorted(lines, key=lambda line: line.bbox[3])
    for a, b in zip(ordered, ordered[1:]):
        tolerance = min(a.font_size, b.font_size)
        if (abs(a.bbox[3] - b.bbox[3]) < .5 * tolerance
                and max(a.bbox[0], b.bbox[0]) - min(a.bbox[2], b.bbox[2]) > tolerance):
            cells.update((a, b))
    return cells


def _code_lines(lines):
    """Track indented suites even when a PDF splits them across blocks."""
    suite = previous = None
    for line in lines:
        text = line.text.strip()
        if suite:
            indented = (line.text[:1].isspace() or
                        line.bbox[0] > suite.bbox[0] + .5 * suite.font_size)
            gap = line.bbox[1] - previous.bbox[3]
            if gap > line.font_size or gap < -2 * line.font_size or not indented:
                suite = None
        if not suite and re.match(r"^(?:async\s+)?(?:def|class|if|for|while|with)\s+.+:\s*$", text):
            suite = line
        if suite:
            yield line
        previous = line


def _kind(line, size, cells, isolated):
    text = line.text.strip()
    if line.monospace or re.match(r"^(def |class |import |from \S+ import |function )", text):
        return "code"
    if line in cells or re.search(r"\S\s{3,}\S|[=∑∫√≈≤≥]|\w\^\d", text):
        return "protected"
    if len(text) <= 120 and (line.font_size >= size * 1.2 or
                             (isolated and line.is_bold and not text.endswith((".", "!", "?")))):
        return "heading"
    return "body"


def _format_code(blocks):
    """Reunite nearby code lines split into PDF blocks by horizontal shifts."""
    result = []
    for block in blocks:
        if block.kind == "code" and result and result[-1].kind == "code":
            last, first = result[-1].lines[-1], block.lines[0]
            distance = first.bbox[3] - last.bbox[3]
            if .5 * last.font_size <= distance <= 1.65 * last.font_size:
                result[-1].lines.extend(block.lines)
                continue
        result.append(block)

    for block in result:
        if block.kind != "code":
            continue
        # Cluster near-identical starts to tolerate PDF rounding errors.
        levels = {}
        start = None
        level = -1
        for line in sorted(block.lines, key=lambda row: row.bbox[0]):
            x = line.bbox[0]
            if start is None or x - start > .4 * line.font_size:
                start = x
                level += 1
            levels[x] = level
        block.clean_text = "\n".join(
            line.text if line.text[:1].isspace() else "    " * levels[line.bbox[0]] + line.text
            for line in block.lines
        )
    return result


def _opening_title(lines, height):
    """Compare the full opening run with the next nearby font size."""
    first = previous = lines[0]
    for index, line in enumerate(lines[1:], 1):
        distance = line.bbox[3] - previous.bbox[3]
        if previous.bbox[1] >= .5 * height or not 0 < distance <= .25 * height:
            break
        if abs(first.font_size - line.font_size) <= .5:
            previous = line
            continue
        if (distance >= line.font_size and first.font_size >= 1.5 * line.font_size
                and not previous.text.rstrip().endswith((".", "!", "?"))):
            return set(lines[:index])
        break
    return set()


def classify(page: PDFPage) -> None:
    lines = [line for block in page.blocks if block.kind == "body" for line in block.lines]
    if not lines:
        return
    sizes = Counter()
    for line in lines:
        sizes[round(line.font_size, 1)] += len(line.text.strip())
    size = sizes.most_common(1)[0][0]
    title = _opening_title(lines, page.height)
    cells = _aligned_cells(lines)
    code = set(_code_lines(lines))
    result = []
    for block in page.blocks:
        if block.kind != "body":
            result.append(block)
            continue
        def category(line):
            if line in code:
                return "code"
            kind = _kind(line, size, cells, len(block.lines) == 1)
            return "heading" if kind == "body" and line in title else kind

        for kind, group in groupby(block.lines, category):
            result.append(PDFBlock(list(group), kind))
    page.blocks = _format_code(result)


LIST_ITEM = re.compile(r"^(?:[-*•▪–]|\(?\d+[.)]|[a-zA-Z][.)])\s+")
# A hard hyphen may be part of a compound. Only drop it for likely
# word fragments; preserve ambiguous forms such as re-creation.
FRAGMENT = re.compile(
    r"^(?:tions?|sions?|ments?|ness|ities|ity|ing|ings|able|ible|"
    r"ations?|ally|ically|els?|ences?|ization)\b"
)


def _hyphenated(left: str, right: str) -> bool:
    return left.endswith("-") and left[-2:-1].isalnum() and right[:1].isalnum()


def _starts_item(previous: str, text: str) -> bool:
    # "19. The ..." can finish "COVID-" rather than start item 19.
    if _hyphenated(previous, text) and re.match(r"^\d+\.\s", text):
        return False
    return bool(LIST_ITEM.match(text))


def join_text(left: str, right: str) -> str:
    left, right = left.rstrip(), right.lstrip()
    if left.endswith("\u00ad"):
        return left[:-1] + right
    if _hyphenated(left, right):
        stem = left.split()[-1][:-1].lower()
        if right[0].islower() and stem.isalpha() and len(stem) >= 3 and (
            FRAGMENT.match(right) or (stem == "under" and re.match(r"stand(?:s|ing|able)?\b", right))
        ):
            left = left[:-1]
        return left + right
    return left + " " + right


def _text_start(line):
    # The line box includes literal whitespace. Approximate a proportional
    # space as a quarter em when comparing it with positioned text.
    prefix = line.text[:len(line.text) - len(line.text.lstrip())]
    return line.bbox[0] + len(prefix.expandtabs(4)) * line.font_size * .25


def _continues_list(marker, previous, line, item):
    # PDF writers can encode hanging indentation with spaces, coordinates
    # or a separate text block. Always measure from the last list marker.
    size = marker.font_size
    indent = _text_start(line) - _text_start(marker)
    gap = line.bbox[1] - previous.bbox[3]
    if not (-size < gap <= .45 * size and -.5 * size <= indent <= 5 * size):
        return False
    return item or indent > .4 * size


def clean_body(page: PDFPage) -> None:
    # Keep one source index per paragraph, even when MuPDF groups two
    # paragraphs together. Otherwise a link could absorb the next one.
    blocks = []
    current = marker = None
    for block in page.blocks:
        if block.kind != "body":
            blocks.append(block)
            current = marker = None
            continue
        if marker is None:
            current = None
        for line in block.lines:
            text = re.sub(r"[ \t]+", " ", line.text.strip())
            previous = current.lines[-1] if current else None
            item = _starts_item(previous.text.rstrip() if previous else "", text)
            if marker:
                new_block = not _continues_list(marker, previous, line, item)
            else:
                new_block = (previous is None or item or
                             line.bbox[1] - previous.bbox[3] > .45 * line.font_size or
                             line.bbox[0] - previous.bbox[0] > line.font_size)
            if item:
                marker = line
            elif new_block:
                marker = None
            if new_block:
                current = PDFBlock([line])
                current.clean_text = text
                blocks.append(current)
            else:
                current.lines.append(line)
                if item:
                    current.clean_text += "\n" + text
                else:
                    current.clean_text = join_text(current.clean_text, text)
    page.blocks = blocks


def link(left: PDFPage, right: PDFPage) -> None:
    """Only join adjacent visible body blocks with a plausible continuation."""
    left.continues_to_next = right.continues_from_previous = None
    if not left.visible_indices or not right.visible_indices:
        return
    i, j = left.visible_indices[-1], right.visible_indices[0]
    a, b = left.blocks[i], right.blocks[j]
    if a.kind != "body" or b.kind != "body":
        return
    last, first = a.lines[-1], b.lines[0]
    # Compare unrotated text coordinates relative to each physical page.
    # Leave room for margins, running titles and mirrored binding gutters.
    if (last.bbox[3] < .75 * left.height or first.bbox[1] > .25 * right.height
            or abs(last.bbox[0] / left.width - first.bbox[0] / right.width) > .12
            or abs(last.font_size - first.font_size) > 1):
        return
    end, start = a.clean_text, b.clean_text
    sentence = start[0].islower() and (end[-1].isalpha() or end[-1] in ",;\u00ad")
    if not (sentence or _hyphenated(end, start)):
        return
    if _starts_item(end, start) or LIST_ITEM.match(end):
        return
    left.continues_to_next = (right.page_number, j)
    right.continues_from_previous = (left.page_number, i)
