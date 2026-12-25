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
_AREA = re.compile(r"(?:^|[\s\d/(])(?:[kcdmnµμ]?m|ft|mi|yd)$|\d\s*in$")
_ORDINAL = {"ˢᵗ", "ⁿᵈ", "ʳᵈ", "ᵗʰ"}
_OPERATOR = "=+−×*<>≤≥≈"
_IN_FORMULA = re.compile(rf"(?:[{_OPERATOR}]\s*\w{{1,3}}|[α-ω]\w)$")
_TERM = re.compile(r"(?:^|\W)\w{1,3}$")
_ISOTOPE = re.compile(r"[A-Z][a-z]?(?![a-z])")
_LIGHT = re.compile(r"(?:H|Li|Be)(?![a-z])")  # The isotopes with a single digit.
# A single letter or a short number right before the superscript.
_BASE = re.compile(r"(?:^|[^\w.,])(\d{1,3}|[^\W\d_])$")
# "Phase 2" and "Plan A" are names, while "is 2" and "the R" are values.
_NAME = re.compile(r"(?:\b(?!The\b|An?\b|If\b|In\b|For\b|Use\b|Let\b)[A-Z][a-z]+|\bvitamin)\s(?:\d{1,3}|[A-Z])$")

_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
         "fifteen sixteen seventeen eighteen nineteen").split()
_ORDINALS = ("zeroth first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth "
             "thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth").split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_ROMAN = "I II III IV V VI VII VIII IX X XI XII".split()
# "What I need" and "the X axis" hold no number, while "Phase I" does.
_NUMBERED = ("phase part type stage chapter section volume book war class level grade group category "
             "appendix table figure act unit step title article tier model version").split()
_TIMES = {1: ["once", "single"], 2: ["twice", "double", "both", "pair"]}


def spelled(number, text):
    """How many times a whole number is written in words, such as one, first, II or twenty-six."""
    if number > 99:
        return 0
    if number < 20:
        words = [_ONES[number], _ORDINALS[number], *_TIMES.get(number, ())]
    else:
        tens, one = _TENS[number // 10 - 2], number % 10
        words = ([rf"{tens}[-\s]?(?:{_ONES[one]}|{_ORDINALS[one]})"] if one
                 else [rf"{tens}(?![-\s]?(?:{'|'.join(_ONES[1:10] + _ORDINALS[1:10])})\b)", tens[:-1] + "ieth"])
    text = _RUN.sub(" ", text)
    text = re.sub(r"(?i)(\b(?:per|a|each|every)\s+|/\s*|\d\s*-?\s*)second\b", r"\1", text)  # A unit of time.
    count = len(re.findall(rf"\b(?:{'|'.join(words)})\b", text, re.I))
    if 0 < number <= len(_ROMAN):
        before = rf"(?i:\b(?:{'|'.join(_NUMBERED)}))\s+" if number in (1, 4, 5, 10) else r"\b"
        count += len(re.findall(rf"{before}{_ROMAN[number - 1]}\b", text))
    return count


def superscript(label):
    return label.translate(_SUPER)


def without_trailing_marker(text):
    return re.sub(rf"[\s{SUPERSCRIPTS}]+$", "", text)


def plain(text):
    """The text with its markers written as ordinary characters."""
    return text.translate(_PLAIN)


def next_marker(text, gap, size):
    """Separate two neighbouring labels, which would read as one larger number."""
    return " " if text[-1:] and text[-1] in SUPERSCRIPTS and gap > .08 * size else ""


def _is_value(run, before, after):
    """Whether a superscript is part of a value, such as x², 10⁻⁹, 25 m² or ¹⁴C.

    Text alone cannot settle every case. A small letter or a bare number with a power is
    read as a value, because a wrong note would add a stray number to the translation.
    """
    if before[-1:] in ("⁻", "⁺") or run in _ORDINAL and before[-1:].isdigit():
        return True
    if (run[0].isdigit() and (before[-1:].isspace() or before[-1:] in ("(", "[") or len(run) > 1 and not before)
            and (_ISOTOPE if len(run) > 1 else _LIGHT).match(after)):
        return True
    if run in "²³" and _AREA.search(before):
        return True
    if _IN_FORMULA.search(before) or (after.lstrip()[:1] or " ") in _OPERATOR and _TERM.search(before):
        return True
    base = _BASE.search(before)
    if not base or run == "¹":
        return False
    base = base[1]
    if base == "10":
        return True
    if _NAME.search(before):
        return False
    if base.isdigit():
        return run in "²³" or base == "2" or run in "ⁿᵏˣᵐᵗⁱʲᵖ"
    return base.islower() or len(run) == 1


def find_markers(text):
    return [match[0] for match in _RUN.finditer(text)
            if not _is_value(match[0], text[:match.start()], text[match.end():])]


def _digits(label):
    return "".join(f"[{d}{chr(0x6F0 + int(d))}{chr(0x660 + int(d))}]" if d.isdigit() else d
                   for d in label)


def _plain_forms(label, cell):
    """Ways a model writes a label without raising it, and what makes each one ambiguous."""
    number = _digits(label)
    noted = rf"\s*(?:\[\s*{number}\s*\]|\^\s*{number}(?!\w)\s*\^?)"
    yield noted, noted
    if label.isdigit():
        yield (rf"(?<=[^\W\d_]|[.!?؟،؛:»)”\"]){number}(?![\w%٪]|[.,٫٬]\d)"
               rf"|(?<=[.!?؟،؛:»)”\"])\s+{number}\s*$"), rf"(?<!\d){number}(?!\d)"
    if cell:  # A short cell has no sentence around a label at its end.
        yield rf"\s+(?:{number}|\({number}\))\s*$", rf"(?<!\w){number}(?!\w)"


def _in_latin_name(match, label, source):
    """Whether a digit belongs to a name such as CO2 that the source does not mark."""
    name = re.search(r"[A-Za-z]+$", match.string[:match.start()])
    return bool(name and match[0][0].isdigit()
                and not re.search(rf"(?<![A-Za-z]){name[0]}{superscript(label)}", source, re.I))


def _find_plain(label, text, source, cell):
    """The only place where the text can mean this label, or None."""
    plain_source = _RUN.sub(" ", source)
    # The model can write a number of the source as a digit, as in Phase one.
    worded = label.isdigit() and spelled(int(label), source)
    for i, (form, ambiguous) in enumerate(_plain_forms(label, cell)):
        if re.search(ambiguous, plain_source) or i and worded:
            continue
        found = [m for m in re.finditer(form, text)
                 if not re.search(r"\d[.,،٫٬:]$", text[:m.start()]) and not _in_latin_name(m, label, source)]
        if len(found) == 1:
            return found[0]
    return None


def _separate(source, text):
    """Undo a model joining neighbouring labels, such as ⁷ ⁸, into one number."""
    runs = set(_RUN.findall(source))
    for match in re.finditer(rf"[{SUPERSCRIPTS}]+(?:\s+[{SUPERSCRIPTS}]+)+", source):
        parts = match[0].split()
        joined = "".join(parts)
        if joined not in runs:
            text = re.sub(rf"(?<![{SUPERSCRIPTS}]){joined}(?![{SUPERSCRIPTS}])", " ".join(parts), text)
    return text


def restore_markers(source, text, draft=None, *, cell=False):
    """Return the translation with every marker of the source.

    A marker the model wrote as ordinary digits is raised again only when it cannot be
    a real number of the text. A lost marker goes to the end. With `draft`, markers
    the reader already removed from the draft stay removed. `cell` marks a table cell.
    """
    text = _separate(source, text)
    wanted = Counter(find_markers(source))
    if draft is not None:
        wanted &= Counter(_RUN.findall(draft))
    missing = wanted - Counter(_RUN.findall(text))
    lost = []
    for marker in find_markers(source):
        if not missing[marker]:
            continue
        missing[marker] -= 1
        found = _find_plain(plain(marker), text, source, cell)
        if found:
            text = text[:found.start()] + marker + text[found.end():]
        else:
            lost.append(marker)
    for marker in lost:
        text = text.rstrip()
        # Two adjacent markers would read as one larger number.
        text += (" " if text[-1:] and text[-1] in SUPERSCRIPTS else "") + marker
    return text
