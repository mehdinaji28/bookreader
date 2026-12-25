"""Footnote markers written as Unicode superscripts, in the source and its translation."""
import re
from collections import Counter

from .paragraphs import SUPERSCRIPT_LETTERS, SUPERSCRIPTS

_SUPER = str.maketrans("0123456789abcdefghijklmnoprstuvwxyz",
                       "⁰¹²³⁴⁵⁶⁷⁸⁹" + SUPERSCRIPT_LETTERS)
_PLAIN = {v: k for k, v in _SUPER.items()}
_RUN = re.compile(f"[{SUPERSCRIPTS}]+")
# q has no superscript letter in common fonts.
LABEL = re.compile(r"\d{1,3}|[a-pr-z]")
# 10⁹, x² and 25 m² are values, not references to a note.
_POWER = re.compile(r"(?:^|[\s(×*/=+−-])(?:\d{1,3}|[^\W\d_])$")
_AREA = re.compile(r"(?:^|[\s\d/(])(?:[kcdmnµμ]?m|ft)$")


def superscript(label):
    return label.translate(_SUPER)


def without_trailing_marker(text):
    return text.rstrip().rstrip(SUPERSCRIPTS).rstrip()


def find_markers(text):
    result = []
    for match in _RUN.finditer(text):
        before = text[:match.start()]
        if before and (_POWER.search(before) or (match[0] in "²³" and _AREA.search(before))):
            continue
        result.append(match[0])
    return result


def _digits(label):
    return "".join(f"[{d}{chr(0x6F0 + int(d))}{chr(0x660 + int(d))}]" if d.isdigit() else d
                   for d in label)


def _plain_form(label):
    """The label in brackets or carets, or digits stuck to the end of a word."""
    number = _digits(label)
    forms = rf"\s*(?:\[\s*{number}\s*\]|\^\s*{number}\s*\^?)"
    if label.isdigit():
        forms += (rf"|(?<=[^\W\d_]|[.!?؟،؛:»)”\"]){number}(?![\w%٪]|[.,٫٬]\d)"
                  rf"|(?<=[.!?؟،؛:»)”\"])\s+{number}\s*$")
    return re.compile(forms)


def restore_markers(source, text, draft=None):
    """Return the translation with every marker of the source.

    A marker the model wrote as ordinary digits is raised again only when it cannot be
    a real number of the text. A lost marker goes to the end. With `draft`, markers
    the reader already removed from the draft stay removed.
    """
    wanted = Counter(find_markers(source))
    if draft is not None:
        wanted &= Counter(_RUN.findall(draft))
    missing = wanted - Counter(_RUN.findall(text))
    plain_source = _RUN.sub(" ", source)
    lost = []
    for marker in find_markers(source):
        if not missing[marker]:
            continue
        missing[marker] -= 1
        label = marker.translate(_PLAIN)
        if not re.search(rf"(?<!\d){_digits(label)}(?!\d)", plain_source):
            found = [m for m in _plain_form(label).finditer(text)
                     if not re.search(r"\d[.,،٫٬:]$", text[:m.start()])]
            if len(found) == 1:
                text = text[:found[0].start()] + marker + text[found[0].end():]
                continue
        lost.append(marker)
    for marker in lost:
        text = text.rstrip()
        # Two adjacent markers would read as one larger number.
        text += (" " if text[-1:] and text[-1] in SUPERSCRIPTS else "") + marker
    return text
