"""Conservative cleanup rules for extracted PDF text."""
import re
from collections import Counter
from itertools import groupby

from .pdf_structure import PDFPage, PDFBlock

# Match a margin by edge, relative baseline, type size and normalized text.
Margin = tuple[str, int, int, str]
Profile = frozenset[tuple[int, Margin]]
NUMBER = re.compile(r"[-–— ]*(\d{1,9})[-–— ]*")


def margin_key(line, page: PDFPage) -> Margin | None:
    height = page.height
    _, top, _, bottom = line.bbox
    if bottom <= height * .1:
        edge = "header"
    elif top >= height * .9:
        edge = "footer"
    else:
        return None
    text = line.text.casefold().strip()
    if not text or len(text) > 120:
        return None
    if match := NUMBER.fullmatch(text):
        # A folio tracks the physical page, possibly with an offset for
        # front matter. Keep separate columns on the same baseline distinct.
        center = (line.bbox[0] + line.bbox[2]) / 2
        column = round(center / page.width * 10)
        offset = int(match[1]) - page.page_number
        edge += "_number"
        text = f"column={column},offset={offset}"
    else:
        # Don't mask numbers inside references or chapter titles.
        text = re.sub(r"^\d+(?:\s*[|–—-]\s+|\s{2,})", "# ", text)
        text = re.sub(r"(?:(?:^|\s)page\s+|\s+[|–—-]\s*|\s{2,})\d+$", " #", text)
        text = " ".join(text.split())
    return edge, round(bottom / height * 100), round(line.font_size), text


def _margin_keys(page):
    keys, rows = {}, {}
    for block in page.blocks:
        for line in block.lines:
            key = margin_key(line, page)
            if key:
                keys[line] = key
                rows.setdefault(key[1], []).append(line)
    # A value between other cells can be a sequential table column.
    for row in rows.values():
        if len(row) >= 3:
            for line in sorted(row, key=lambda cell: cell.bbox[0])[1:-1]:
                keys.pop(line, None)
    return keys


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
    keys = _margin_keys(page)
    blocks = []
    parity = 1 if page.page_number % 2 else 2
    for block in page.blocks:
        body = []
        for line in block.lines:
            key = keys.get(line)
            if key and ((0, key) in profile or (parity, key) in profile):
                if body:
                    blocks.append(PDFBlock(body))
                    body = []
                kind = "page_number" if key[0].endswith("_number") else key[0]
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


def classify(page: PDFPage) -> None:
    lines = [line for block in page.blocks if block.kind == "body" for line in block.lines]
    if not lines:
        return
    sizes = Counter()
    for line in lines:
        sizes[round(line.font_size, 1)] += len(line.text.strip())
    size = sizes.most_common(1)[0][0]
    # A long opening title can outweigh the whole body on a sparse page.
    # Compare against nearby text, excluding small notes at the bottom.
    if len(lines) >= 2:
        first, following = lines[:2]
        distance = following.bbox[3] - first.bbox[3]
        if (first.bbox[1] < .5 * page.height
                and following.font_size <= distance <= .25 * page.height
                and first.font_size >= 1.5 * following.font_size
                and not first.text.rstrip().endswith((".", "!", "?"))):
            size = min(size, following.font_size)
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
            return _kind(line, size, cells, len(block.lines) == 1)

        for kind, group in groupby(block.lines, category):
            result.append(PDFBlock(list(group), kind))
    page.blocks = result


LIST_ITEM = re.compile(r"^(?:[-*•▪–]|\(?\d+[.)]|[a-zA-Z][.)])\s+")
# A hard hyphen may be part of a compound. Only drop it for likely
# word fragments; preserve ambiguous forms such as re-creation.
FRAGMENT = re.compile(
    r"^(?:tions?|sions?|ments?|ness|ities|ity|ing|ings|able|ible|"
    r"ations?|ally|ically|els?|ences?|ization)\b"
)


def _hyphenated(left: str, right: str) -> bool:
    return left.endswith("-") and left[-2:-1].isalnum() and right[:1].isalnum()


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


def _continues_list(marker, previous, line, item):
    # PDF writers can encode hanging indentation with spaces, coordinates
    # or a separate text block. Always measure from the last list marker.
    size = marker.font_size
    indent = line.bbox[0] - marker.bbox[0]
    gap = line.bbox[1] - previous.bbox[3]
    if not (-size < gap <= .45 * size and -.5 * size <= indent <= 5 * size):
        return False
    return item or indent > .4 * size or line.text[:1].isspace()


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
            item = bool(LIST_ITEM.match(text))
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
    if LIST_ITEM.match(start) or LIST_ITEM.match(end):
        return
    left.continues_to_next = (right.page_number, j)
    right.continues_from_previous = (left.page_number, i)
