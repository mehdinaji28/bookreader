"""Translate addressed text cells and commit only a complete, validated grid."""
from collections import Counter
import json
import re

from . import ollama_service as ollama
from .glossary import select_cell_terms
from .markers import restore_markers, spelled
from .paragraphs import QUANTITY, has_letters, has_words, text_cells
from .translation_repository import Version


_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٫٬٪−", "01234567890123456789.,%-")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        result[key] = value if key not in result else None
    return result


def _normalize(number):
    compact = "".join(number.translate(_DIGITS).split())
    # Compare .5 and 0.5 equally, without changing the saved source spelling.
    return re.sub(r"^([+-]?)\.", r"\g<1>0.", compact)


def _quantities(value, original):
    """The quantities of a translated cell that must match the numbers of its source.

    A model can write a number word of the source as a digit, as in Phase one.
    """
    found = list(QUANTITY.finditer(value))
    extra = Counter(map(_normalize, (m[0] for m in found)))
    extra -= Counter(map(_normalize, QUANTITY.findall(original)))
    worded = {n: min(count, spelled(int(n), original)) for n, count in extra.items() if n.isdecimal()}
    kept = []
    for match in found:
        number = _normalize(match[0])
        if worded.get(number):
            worded[number] -= 1
        else:
            kept.append(match)
    return kept


class CellError(ollama.OllamaError):
    def __init__(self, message, valid):
        super().__init__(message)
        self.valid = valid


def validate_cells(raw, source):
    raw = raw.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.I | re.S)
    if fenced:
        raw = fenced[1]
    try:
        translated = json.loads(raw, object_pairs_hook=_unique)
    except ValueError as exc:
        raise CellError("پاسخ مدل برای جدول، JSON معتبر نیست.", {}) from exc
    if not isinstance(translated, dict) or translated.keys() - source.keys():
        raise CellError("شناسه‌های پاسخ مدل با سلول‌های جدول مطابقت ندارند.", {})
    valid = {}
    errors = []
    for key, original in source.items():
        value = translated.get(key)
        if not isinstance(value, str) or not value.strip():
            errors.append((key, "پاسخ سلول خالی، تکراری یا نامعتبر است"))
            continue
        if has_words(original) and not has_words(value):
            errors.append((key, "مدل متن سلول را حذف کرد"))
            continue
        value = restore_markers(original, value, cell=True)
        numbers = QUANTITY.findall(original)
        value = value.strip()
        found = _quantities(value, original)
        if list(map(_normalize, numbers)) != [_normalize(match[0]) for match in found]:
            errors.append((key, "مدل مقدار عددی یا واحد سلول را تغییر داد"))
            continue
        for match, number in zip(reversed(found), reversed(numbers)):
            value = value[:match.start()] + number + value[match.end():]
        valid[key] = value
    if errors:
        key, reason = errors[0]
        r, c = re.match(r"r(\d+)c(\d+)", key).groups()
        raise CellError(f"جدول، سطر {int(r)+1}، ستون {int(c)+1}، {reason}.", valid)
    return valid


def _repair_inputs(source):
    """Keep numeric runs outside the repair request."""
    fragments = {}
    templates = {}
    for key, value in source.items():
        parts = re.split(f"({QUANTITY.pattern})", value)
        for i in range(0, len(parts), 2):
            part = parts[i]
            if not has_letters(part):
                continue
            name = key if len(parts) == 1 else f"{key}s{i // 2}"
            fragments[name] = part.strip()
            parts[i] = (part[:len(part) - len(part.lstrip())], name, part[len(part.rstrip()):])
        templates[key] = parts
    return fragments, templates


def same_numbers(term):
    # A cell is refused when its numbers change, so such a translation could never be saved.
    source, target = (Counter(map(_normalize, QUANTITY.findall(text))) for text in (term.source, term.target))
    return source == target


async def translate_table(grid, language, model, background, terms=(), subject=None):
    model = await ollama._resolve_model(model)
    terms = list(filter(same_numbers, terms))

    async def batch(items, *, repair=True):
        source = dict(items)
        usage = ollama.GenerationUsage()
        parts = [part async for part in ollama.stream_translate(
            json.dumps(source, ensure_ascii=False), language, model,
            usage=usage, background=background, table_keys=list(source),
            glossary=select_cell_terms(source.values(), terms), subject=subject,
        )]
        # Only retry smaller groups if the model actually hit its output limit.
        if usage.done_reason == "length" and len(items) > 1:
            mid = len(items) // 2
            return await batch(items[:mid], repair=repair) | await batch(items[mid:], repair=repair)
        raw = "".join(parts)
        ollama.validate_generation(usage.done, usage.done_reason, raw)
        try:
            return validate_cells(raw, source)
        except CellError as error:
            if not repair:
                raise
            values = error.valid
        pending = {key: value for key, value in source.items() if key not in values}
        fragments, templates = _repair_inputs(pending)
        # One bounded repair pass. Never publish partial cells or model JSON.
        retry = list(fragments.items())
        if not values and len(retry) > 1:
            mid = len(retry) // 2
            fixed = await batch(retry[:mid], repair=False) | await batch(retry[mid:], repair=False)
        else:
            fixed = await batch(retry, repair=False)
        for key, parts in templates.items():
            values[key] = "".join(
                part if isinstance(part, str) else part[0] + fixed[part[1]] + part[2]
                for part in parts
            )
        return validate_cells(json.dumps(values), source)

    values = await batch(list(text_cells(grid)))
    cells = tuple(tuple(values.get(f"r{r}c{c}", value) for c, value in enumerate(row))
                  for r, row in enumerate(grid))
    text = "\n".join("\t".join(cell.replace("\n", " ").replace("\t", " ") for cell in row)
                     for row in cells)
    return Version(text, model=model, prompt_version="table-v2", cells=cells,
                   settings=tuple((k, str(v)) for k, v in ollama.generation_options().items()))
