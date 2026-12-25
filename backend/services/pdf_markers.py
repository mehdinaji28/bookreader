"""Attach small raised note labels to the word they belong to, before any grouping."""
from dataclasses import replace

import fitz

from .markers import LABEL, superscript
from .paragraphs import SUPERSCRIPTS
from .pdf_structure import PDFBlock

SMALLER = .9  # A label is clearly smaller than the text it refers from.


def _raised(label, host):
    lift = (host.bbox[3] - label.bbox[3]) / host.font_size
    return .15 <= lift <= 1.1 and label.bbox[3] > host.bbox[1]


def _place(label, host):
    """How a label sits next to a line: (rank, distance), smaller is better."""
    size = host.font_size
    if size <= 0 or not _raised(label, host):
        return None
    small = label.font_size <= SMALLER * size
    after = label.bbox[0] - host.bbox[2]
    before = host.bbox[0] - label.bbox[2]
    if small and -.3 * size <= after <= .3 * size:
        return 0, abs(after)
    if small and after < 0 and before < 0:
        return 1, 0
    # The note itself can open with a label as large as its small text.
    clearly_raised = host.bbox[3] - label.bbox[3] >= .3 * size and label.font_size <= 1.05 * size
    if (small or clearly_raised) and -.1 * size <= before <= .8 * size:
        return 2, abs(before)
    return None


def _letters_before(label, host, rows):
    """Count the visible characters left of a label that sits in a gap of the line."""
    chars = rows.get(host.bbox)
    if not chars:
        return None
    slack = .3 * host.font_size
    left = [c for c in chars if (c["bbox"][0] + c["bbox"][2]) / 2 < label.bbox[0]]
    right = [c for c in chars if (c["bbox"][0] + c["bbox"][2]) / 2 >= label.bbox[0]]
    if (not left or not right or max(c["bbox"][2] for c in left) > label.bbox[0] + slack
            or min(c["bbox"][0] for c in right) < label.bbox[2] - slack):
        return None
    return len(left)


def _insert(text, count, mark):
    """Put a mark after the given number of visible characters, ignoring earlier marks."""
    end = 0
    for i, ch in enumerate(text):
        if ch.isspace():
            continue
        if ch in SUPERSCRIPTS:
            if count == 0:
                end = i + 1
            continue
        if count == 0:
            break
        count -= 1
        end = i + 1
    rest = text[end:]
    return text[:end] + mark + (rest if rest[:1].isspace() or not rest[:1].isalnum() else " " + rest)


def _raw_rows(source):
    """Visible characters of every line, keyed by the line's position."""
    flags = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
    return {tuple(line["bbox"]): [c for span in line["spans"] for c in span["chars"]
                                  if not c["c"].isspace()]
            for block in source.get_text("rawdict", flags=flags)["blocks"]
            for line in block.get("lines", [])}


def attach_markers(source, page):
    lines = [line for block in page.blocks if block.kind == "body" for line in block.lines]
    labels = [line for line in lines if LABEL.fullmatch(line.text.strip())]
    if not labels:
        return
    changed = {id(line): line for line in lines}  # original identity -> current line, or None
    original = {id(line): line for line in lines}
    rows = None
    # Left to right, so that a second label can follow the first one.
    for label in sorted(labels, key=lambda line: line.bbox[0]):
        places = [(place, key) for key, host in changed.items()
                  if host is not None and key != id(label) and (place := _place(label, host))]
        if not places:
            continue
        (side, _), key = min(places)
        host = changed[key]
        mark = superscript(label.text.strip())
        x0, y0, x1, y1 = host.bbox
        if side == 0:
            changed[key] = replace(host, text=host.text.rstrip() + mark,
                                   bbox=(x0, y0, max(x1, label.bbox[2]), y1))
        elif side == 1:
            if rows is None:
                rows = _raw_rows(source)
            count = _letters_before(label, original[key], rows)
            if count is None:
                continue
            changed[key] = replace(host, text=_insert(host.text, count, mark))
        else:
            changed[key] = replace(host, text=f"{mark} {host.text.lstrip()}",
                                   bbox=(min(x0, label.bbox[0]), y0, x1, y1))
        changed[id(label)] = None
    blocks = []
    for block in page.blocks:
        if block.kind != "body":
            blocks.append(block)
            continue
        kept = [line for old in block.lines if (line := changed[id(old)]) is not None]
        if kept:
            blocks.append(PDFBlock(kept))
    page.blocks = blocks
