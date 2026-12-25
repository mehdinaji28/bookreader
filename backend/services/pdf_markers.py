"""Attach small raised note labels to the word they belong to, before any grouping."""
from dataclasses import replace
from itertools import accumulate

import fitz

from .markers import LABEL, next_marker, superscript
from .pdf_structure import CLEARLY_RAISED, RAISED, PDFBlock, baseline, visible

SMALLER = .9  # A label is clearly smaller than the text it refers from.


def _place(label, host, lift):
    """How a label sits next to a line: (rank, distance), smaller is better.

    `lift` is the height of its baseline above the baseline of the line.
    """
    size = host.font_size
    if size <= 0 or not RAISED * size <= lift <= 1.1 * size or label.bbox[3] <= host.bbox[1]:
        return None
    small = label.font_size <= SMALLER * size
    after = label.bbox[0] - host.bbox[2]
    before = host.bbox[0] - label.bbox[2]
    if small and -.3 * size <= after <= .3 * size:
        return 0, abs(after)
    if small and after < 0 and before < 0 and lift <= .9 * size:
        return 1, 0
    # The note itself can open with a label as large as its small text.
    clearly_raised = lift >= CLEARLY_RAISED * size and label.font_size <= 1.05 * size
    if (small or clearly_raised) and -.1 * size <= before <= .8 * size:
        return 2, abs(before)
    return None


def _position(label, host, rows):
    """Where a label sits in a gap of the line: (index, distance, end).

    The index counts visible characters. The label follows the character before it, or
    opens the next word when it is clearly closer to that word, as in the ¹⁴C.
    """
    chars = [c for span in rows[host.bbox] for c in visible(span)]
    slack = .3 * host.font_size
    left = [c for c in chars if (c["bbox"][0] + c["bbox"][2]) / 2 < label.bbox[0]]
    right = [c for c in chars if (c["bbox"][0] + c["bbox"][2]) / 2 >= label.bbox[0]]
    if not left or not right:
        return None
    before = label.bbox[0] - max(c["bbox"][2] for c in left)
    after = min(c["bbox"][0] for c in right) - label.bbox[2]
    if before < -slack or after < -slack:
        return None
    # A label has room of its own in the line. A chapter number above a title only
    # stands over its letters, or over the ordinary space between two of its words.
    width, free, size = label.bbox[2] - label.bbox[0], before + after, host.font_size
    spaced = len(left) in accumulate(map(len, host.text.split()))  # Between two words.
    if free < -.2 * width or spaced and free < .1 * size and free + width <= .3 * size:
        return None
    opens = before > .2 * host.font_size and after < before
    return len(left), opens, before, label.bbox[0], label.bbox[2]


def _insert(text, places, size):
    """Put labels into the original text of a line, from their (position, mark) pairs."""
    visible = [i for i, ch in enumerate(text) if not ch.isspace()]
    result, done, right = "", 0, None
    for i, ((count, opens, before, x0, x1), mark) in enumerate(places):
        at = visible[count] if opens else visible[count - 1] + 1
        if at != done:
            right = None
        result += text[done:at]
        result += next_marker(result, before if right is None else x0 - right, size) + mark
        done, right = at, x1
        last = i + 1 == len(places) or places[i + 1][0][0] != count
        if last and not opens and text[at:at + 1].isalnum():
            result += " "
    return result + text[done:]


def _raw_rows(source):
    """Runs of every line with their characters, keyed by the line's position."""
    flags = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
    return {tuple(line["bbox"]): [span for span in line["spans"] if visible(span)]
            for block in source.get_text("rawdict", flags=flags)["blocks"]
            for line in block.get("lines", [])}


def _baseline(line, rows):
    return baseline(max(rows[line.bbox], key=lambda span: len(visible(span))))


def attach_markers(source, page):
    lines = [line for block in page.blocks if block.kind == "body" for line in block.lines]
    labels = [line for line in lines if LABEL.fullmatch(line.text.strip())]
    if not labels:
        return
    changed = {id(line): line for line in lines}  # original identity -> current line, or None
    original = {id(line): line for line in lines}
    inside, head, tail = {}, {}, {}  # labels by the identity of their line
    rows = _raw_rows(source)
    heights = {id(line): _baseline(line, rows) for line in lines}
    # Left to right, so that a second label can follow the first one.
    for label in sorted(labels, key=lambda line: line.bbox[0]):
        places = [(place, key) for key, host in changed.items()
                  if host is not None and key != id(label)
                  and (place := _place(label, host, heights[key] - heights[id(label)]))]
        if not places:
            continue
        (side, _), key = min(places)
        host = changed[key]
        mark = superscript(label.text.strip())
        x0, y0, x1, y1 = host.bbox
        if side == 0:
            # The box of a line can end with a space, so only a real gap is positive.
            gap = label.bbox[0] - x1
            tail[key] = tail.get(key, "") + next_marker(host.text.rstrip(), gap, host.font_size) + mark
        elif side == 1:
            position = _position(label, original[key], rows)
            if position is None:
                continue
            inside.setdefault(key, []).append((position, mark))
        else:
            head[key] = mark + " "
        text = _insert(original[key].text, inside.get(key, ()), host.font_size)
        if key in head:
            text = head[key] + text.lstrip()
        if key in tail:
            text = text.rstrip() + tail[key]
        changed[key] = replace(host, text=text,
                               bbox=(min(x0, label.bbox[0]), y0, max(x1, label.bbox[2]), y1))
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
