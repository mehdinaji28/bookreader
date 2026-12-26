"""Terms of a book: names and phrases that keep one approved translation."""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from functools import lru_cache
import re
import time
import unicodedata

from fastapi.concurrency import run_in_threadpool
import httpx

from . import ollama_service as ollama
from .paragraphs import SUPERSCRIPTS, text_cells

MAX_SOURCE = 120
MAX_TARGET = 200

_APOSTROPHE = "['’‘ʼ]"
# A footnote mark is written onto its word (Harrow¹), but it is not a letter of it.
_LETTER = rf"[^\W{SUPERSCRIPTS}]"
# Letters of a word, with the half-space that joins the parts of a Persian word.
_INSIDE = rf"(?:{_LETTER}|\u200c)"
# Harrow'll holds the word Harrow, but Don't does not hold Don.
_CONTRACTION = rf"{_APOSTROPHE}(?!(?i:s|ll|d|re|ve|m)(?!{_INSIDE})){_LETTER}"


@dataclass(frozen=True)
class Term:
    """One row of the glossary. `count`, `first_page` and `example` come from a scan."""
    id: int
    source: str
    target: str
    suggested: bool
    state: str
    origin: str
    count: int | None
    first_page: int | None
    example: str | None
    revision: int


class TermConflict(ValueError):
    """The change cannot be applied to the term as it is now."""

    def __init__(self, message, term):
        super().__init__(message)
        self.term = term


def one_line(text):
    return " ".join(text.split())


def term_key(source):
    """Spacing and the shape of an apostrophe do not make another term.

    Case does for a single word: Will is a person and will is a document.
    """
    key = re.sub(_APOSTROPHE, "'", one_line(source))
    return key.casefold() if " " in key else key


def clean_source(source):
    source = one_line(source)
    if not any(ch.isalpha() for ch in source):
        raise ValueError("اصطلاح را بنویسید.")
    if len(source) > MAX_SOURCE:
        raise ValueError("اصطلاح بیش از حد بلند است.")
    return source


def clean_target(target):
    target = one_line(target)
    if len(target) > MAX_TARGET:
        raise ValueError("معادل بیش از حد بلند است.")
    return target


@lru_cache(maxsize=8192)
def term_pattern(source):
    """Find a term as a whole word, also in the plural and the possessive.

    A single word with a capital is a name, so it must be written the same way:
    "Will" is not in "he will". Every other term is found in any case.
    """
    words = [re.sub(_APOSTROPHE, lambda _: _APOSTROPHE, re.escape(word)) for word in source.split()]
    last = words[-1]
    if re.search(r"[^aeiou\W]y$", source, re.IGNORECASE):
        last = f"(?:{last}|{last[:-1]}ies)"
    body = rf"[{SUPERSCRIPTS}]*\s+".join([*words[:-1], last])
    # Only these endings take "es". Anywhere else it makes another word: plan, planes.
    plural = "e?s" if re.search(r"(?:[sxzo]|[cs]h)$", source, re.IGNORECASE) else "s"
    name = len(words) == 1 and source != source.lower()
    return re.compile(rf"(?<!{_INSIDE}){body}(?:{plural})?(?:{_APOSTROPHE}s?)?(?!{_INSIDE}|{_CONTRACTION})",
                      0 if name else re.IGNORECASE)


@lru_cache(maxsize=2048)
def _stems(source):
    """Letters that every form of the term holds. Checking them first is much faster."""
    words = re.findall(r"\w+", source.casefold()) or [""]
    return (*words[:-1], words[-1].removesuffix("y"))


def longest_first(sources):
    # On a tie the name goes first: "Will" before "will", which matches any case.
    return sorted(sources, key=lambda s: (-len(s), s == s.lower(), s))


def find_terms(text, sources):
    """{source: [start, …]} of the terms in a text. A longer term hides the ones inside it."""
    taken, found = [], {}
    folded = text.casefold()
    for source in longest_first(sources):
        if not all(stem in folded for stem in _stems(source)):
            continue
        for match in term_pattern(source).finditer(text):
            start, end = match.span()
            if all(end <= a or start >= b for a, b in taken):
                taken.append((start, end))
                found.setdefault(source, []).append(start)
    return found


def _approved(terms):
    return [(_stems(t.source), t.source, t.target) for t in terms if t.state == "approved" and t.target]


def _select(text, approved):
    folded = text.casefold()
    likely = {source: target for stems, source, target in approved
              if stems[0] in folded and all(stem in folded for stem in stems)}
    found = find_terms(text, likely) if likely else {}
    return {source: likely[source] for source in sorted(found, key=lambda s: found[s][0])}


def select_terms(text, terms):
    """{source: translation} of the approved terms in this text, in reading order."""
    return _select(text, _approved(terms))


def select_cell_terms(cells, terms):
    """The same for the cells of a table: a term never runs from one cell into the next."""
    approved = _approved(terms)
    return {source: target for cell in cells for source, target in _select(cell, approved).items()}


# ─── Translated paragraphs without the approved translation ──

# The Turkish ı is the small form of I, which is i everywhere else.
_LETTERS = str.maketrans("يىكەı٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "ییکهi01234567890123456789", "ـ")
_GAP = "[\\s\u200c]"


def _bare(text):
    """Without vowel signs and without the differences between a Persian and an Arabic keyboard."""
    text = "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch))
    return text.translate(_LETTERS).casefold()


@lru_cache(maxsize=2048)
def _translation_pattern(target, language):
    """The start must be the start of a word. The end is free, for the endings of the language."""
    letters = [ch for ch in _bare(target) if not re.match(_GAP, ch)]
    ends = {}  # last letter → the forms it takes
    start = rf"(?<!{_LETTER})"
    words = re.findall(r"\w+", _bare(target))
    if language == "ru" and words:  # Every word changes its own end: Москва, в Москве.
        return re.compile(start + r"\W+".join(
            word if word.isascii() else re.escape(word[:max(3, len(word) - 2)]) + r"\w*" for word in words))
    if language == "tr":  # A hard last letter softens before a vowel: kitap, kitabı.
        ends = {"p": "[pb]", "t": "[td]", "k": "[kg]"}
    if language == "ar":  # The article and some short words are written onto the next one.
        start += "(?:[وفبکل]{0,2}(?:ال|ل)?)?"
    elif language == "zh":  # No spaces between words. Only a Latin word has a visible start.
        start = "(?<![a-z0-9])" if letters and letters[0].isascii() else ""
    forms = [*map(re.escape, letters[:-1]), *(ends.get(ch, re.escape(ch)) for ch in letters[-1:])]
    return re.compile(start + f"{_GAP}*".join(forms))


def has_translation(text, target, language):
    return bool(_translation_pattern(target, language).search(_bare(text)))


def missing_terms(paragraphs, terms, language):
    """For each paragraph, the approved terms in it whose translation is not in its translation.

    A paragraph is a list of (source, translation) pairs: one, or one for each cell of a table.
    """
    approved = _approved(terms)
    for pairs in paragraphs:
        yield {source for text, translated in pairs for source, target in _select(text, approved).items()
               if not has_translation(translated, target, language)}


# ─── Finding the terms of a book, without a model ────────────

NAME_TIMES = 2
PHRASE_TIMES = 5
MAX_EXAMPLE = 200
PROGRESS_SECONDS = .15

# Words that never start or end a term.
_COMMON = frozenset("""
a about above across actually after again against ago all almost alone along already also although always am among an
and another any anybody anyone anything are around as ask asked at away back be became because become been before began
begin behind being below beside besides best better between beyond both brought but by call called came can cannot come
comes could did didn different do does doesn doing don done down during each early either else enough especially even
eventually ever every everybody everyone everything example far felt few finally find first five following for found four
from gave get gets getting give given go goes going gone good got great had hadn half hardly has hasn have haven having he
heard held help hence her here hers herself him himself his how however if in indeed inside instead into is isn it its
itself just keep kept knew know known last late later least left less let like likely little long look looked looking lot
made make makes making many may maybe me mean meanwhile might mine more moreover most much must my myself near nearly need
never nevertheless new next no nobody none nor not nothing now nowhere of off often on once one only onto or other others
otherwise our ours ourselves out outside over own part perhaps please possible put quite rather really right round said same
saw say says second see seem seemed seems seen several shall she should show shown since six so some somebody someone
something sometimes soon still such suddenly take taken takes taking tell ten than that the their theirs them themselves
then there therefore these they thing things think third this those though thought three through throughout thus till to
today together told tomorrow too took toward towards tried true try turn turned two under unless until up upon us use used
uses using usually very want wanted was wasn way we well went were weren what whatever when whenever where whereas wherever
whether which while who whole whom whose why will with within without won would wouldn yes yesterday yet you your yours
yourself
""".split())
# Written with a capital, but not terms of this book.
_CALENDAR = frozenset("""
monday tuesday wednesday thursday friday saturday sunday january february march april may june july august september
october november december jan feb mar apr jun jul aug sep sept oct nov dec i mr mrs ms miss dr prof sir madam st
chapter figure fig table section page part equation appendix volume vol note
""".split())
_JOINING = frozenset("of de van von der den la le du al bin ibn".split())
_ENGLISH = frozenset("the of and to that is with for it he she they not this are were had have".split())
_NOT_ADVERB = frozenset("family reply supply assembly anomaly butterfly fly ally bully jelly belly".split())

_WORD = re.compile(rf"(?![\d_]){_LETTER}(?:{_LETTER}|[-‐‑](?={_LETTER}))*")
_ROMAN = re.compile(r"X{0,3}(?:IX|IV|V?I{0,3})")
# A sentence ends at . ! ? … unless the dot belongs to a title, an abbreviation or an initial.
_SENTENCE_END = re.compile(
    r"(?<!\bMr)(?<!\bMrs)(?<!\bMs)(?<!\bDr)(?<!\bProf)(?<!\bSt)(?<!\bvs)(?<!\bFig)(?<!\bNo)(?<!\be\.g)(?<!\bi\.e)"
    r"(?<!\b[A-Z])[.!?…]+[”\"’')\]]*\s+")


@dataclass(frozen=True)
class Passage:
    """Text of one paragraph or cell. Capitals in a heading or a cell prove nothing."""
    page: int
    text: str
    prose: bool = True


@dataclass(frozen=True)
class Found:
    source: str
    count: int
    first_page: int | None = None
    example: str | None = None


class NotEnglish(ValueError):
    def __init__(self):
        super().__init__("پیدا کردن خودکار فقط برای متن انگلیسی کار می‌کند. اصطلاح‌ها را دستی اضافه کنید.")


def _sentences(text):
    start = 0
    for end in _SENTENCE_END.finditer(text):
        yield start, end.end()
        start = end.end()
    if start < len(text):
        yield start, len(text)


def _example(text, position):
    """The sentence around a term on one line, cut to its neighbourhood when it is long."""
    for start, end in _sentences(text):
        if start <= position < end:
            break
    half = MAX_EXAMPLE // 2 - 10
    left, right = max(start, position - half), min(end, position + half)
    if left > start:
        left = text.find(" ", left) + 1
    if right < end:
        right = text.rfind(" ", position, right) if " " in text[position:right] else right
    return ("… " if left > start else "") + one_line(text[left:right]) + (" …" if right < end else "")


def _is_acronym(word):
    return 2 <= len(word) <= 6 and word.isupper() and not _ROMAN.fullmatch(word)


class _Evidence:
    """What the prose says about capitals and repeated words."""

    def __init__(self):
        self.lower = Counter()  # words written in lower case
        self.capital = Counter()  # words with a capital inside a sentence
        self.names = Counter()  # sequences that can only be names
        self.openings = Counter()  # sequences at the start of a sentence: the first word is in doubt
        self.runs = []  # lower-case words that follow each other

    def read(self, text):
        for start, end in _sentences(text):
            sentence = text[start:end]
            words = [m for m in _WORD.finditer(sentence)]
            letters = [w.group() for w in words]
            if not words or len(words) > 1 and all(w.isupper() for w in letters):
                continue
            capitals = sum(w[0].isupper() for w in letters)
            if len(words) <= 12 and capitals > len(words) / 2 and not re.search(r"[.!?…]\W*$", sentence) and capitals > 2:
                continue  # A title that was read as body text.
            self._sentence(sentence, words)

    def _sentence(self, sentence, words):
        name, run, opening, previous = [], [], False, None

        def close_name():
            nonlocal name
            while name and name[-1].lower() in _JOINING:
                name.pop()
            if name:
                (self.openings if opening else self.names)[tuple(name)] += 1
            name = []

        def close_run():
            nonlocal run
            if len(run) > 1:
                self.runs.append(run)
            run = []

        for match in words:
            word = match.group()
            gap = sentence[previous.end():match.start()] if previous else ""
            first = previous is None or bool(re.search("[:“\"‘(\\[—–]", gap))
            if word == "s" and re.fullmatch(_APOSTROPHE, gap):
                close_name(), close_run()
                previous = match
                continue
            if previous is not None and not gap.isspace():
                close_name(), close_run()
            previous = match
            if len(word) > 2 and word[-1] == "s" and _is_acronym(word[:-1]):
                word = word[:-1]
            if not word[0].isupper():
                self.lower[word] += 1
                run.append(word)
                if name and word in _JOINING:
                    name.append(word)
                else:
                    close_name()
                continue
            plain = word.lower()
            if first:
                # "Drift scores …" also counts as the phrase "drift scores".
                close_run()
                run.append(plain)
            else:
                close_run()
                self.capital[word] += 1
            if len(word) == 1 or plain in _CALENDAR or plain in _COMMON or _ROMAN.fullmatch(word) \
                    or (word.isupper() and len(word) > 6):
                close_name()
                continue
            if not name:
                opening = first and not _is_acronym(word)
            name.append(word)
        close_name(), close_run()

    def name_candidates(self):
        def ordinary(word):
            return self.lower[word.lower()] > 5 * self.capital[word]

        proven, total = Counter(), Counter()

        def note(words, times, certain):
            while words and words[0].lower() in _JOINING:
                words = words[1:]
            if not words or len(words) == 1 and certain and not _is_acronym(words[0]) and ordinary(words[0]):
                return
            total[" ".join(words)] += times
            proven[" ".join(words)] += times * certain
            # The parts of "Tavrin of Halden" may be names of their own.
            cut = next((i for i, w in enumerate(words) if w.lower() in _JOINING), None)
            if cut:
                note(words[:cut], times, certain)
                note(words[cut + 1:], times, True)

        for words, times in self.names.items():
            note(words, times, True)
        for words, times in self.openings.items():
            if len(words) > 1 and self.lower[words[0].lower()] > self.capital[words[0]]:
                note(words[1:], times, True)
            else:
                note(words, times, len(words) > 1)
        return [name for name, times in total.items() if proven[name]
                and (times >= NAME_TIMES or " " not in name)]

    def _singular(self, word):
        if word.endswith("ies") and self.lower[word[:-3] + "y"]:
            return word[:-3] + "y"
        if word.endswith("s") and not word.endswith("ss") and self.lower[word[:-1]]:
            return word[:-1]
        return word

    def phrase_candidates(self):
        def content(word):
            return (len(word) > 2 and word not in _COMMON and word not in _CALENDAR
                    and (not word.endswith("ly") or word in _NOT_ADVERB))

        times = Counter()
        for run in self.runs:
            for i, word in enumerate(run):
                if not content(word):
                    continue
                if i + 1 < len(run) and content(run[i + 1]):
                    times[word, self._singular(run[i + 1])] += 1
                if i + 2 < len(run) and content(run[i + 2]) and (run[i + 1] == "of" or content(run[i + 1])):
                    times[word, run[i + 1], self._singular(run[i + 2])] += 1
        return [" ".join(words) for words, n in times.items() if n >= PHRASE_TIMES]


def _check_english(passages):
    latin = other = 0
    words = Counter()
    for passage in passages:
        for word in _WORD.findall(passage.text):
            if word[0] < "ɐ":
                latin += 1
                words[word.lower()] += 1
            else:
                other += 1
    if other > latin or latin >= 50 and sum(words[w] for w in _ENGLISH) < .08 * latin:
        raise NotEnglish()


def _words(text):
    return re.findall(_LETTER + "+", text.casefold())


def _count(passages, sources):
    ordered = longest_first(sources)
    # A book can hold thousands of names. Only a term whose first word is there can be in a passage.
    starting = defaultdict(set)
    for source in ordered:
        starting[(_words(source) or [""])[0]].add(source)
    counts, places = Counter(), {}
    for passage in passages:
        # The first word may also be the only one, in the plural.
        likely = {source for word in set(_words(passage.text))
                  for form in {word, word.removesuffix("s"), word.removesuffix("es"), word.removesuffix("ies") + "y"}
                  for source in starting.get(form, ())}
        for source, starts in find_terms(passage.text, likely).items():
            counts[source] += len(starts)
            places.setdefault(source, (passage, starts[0]))
    return [Found(s, counts[s], places[s][0].page, _example(places[s][0].text, places[s][1]))
            if s in places else Found(s, 0) for s in ordered]


def find_candidates(passages, known=()):
    """Names, acronyms and repeated phrases of an English book, the most frequent first.

    `known` terms are always in the result, with their numbers in this text.
    """
    passages = list(passages)
    _check_english(passages)
    evidence = _Evidence()
    for passage in passages:
        if passage.prose:
            evidence.read(passage.text)
    least = dict.fromkeys(evidence.phrase_candidates(), PHRASE_TIMES)
    least.update(dict.fromkeys(evidence.name_candidates(), NAME_TIMES))
    keys = {term_key(source) for source in known}
    least = {s: n for s, n in least.items() if len(s) <= MAX_SOURCE and term_key(s) not in keys}
    least.update(dict.fromkeys(known, 0))
    # A piece that is only ever used inside a longer term is not counted, so it drops out.
    found = [f for f in _count(passages, least) if f.count >= least[f.source]]
    return sorted(found, key=lambda f: (-f.count, f.first_page or 0, f.source))


def passages_of(paragraph):
    page = paragraph.sources[0].page
    if paragraph.kind == "table":
        return [Passage(page, value, False) for _, value in text_cells(paragraph.cells)]
    return [Passage(page, paragraph.text, paragraph.kind != "heading")] if paragraph.translatable else []


async def scan_book(index, store, language):
    """Read every page, then save all candidates at once. Stopping early changes nothing."""
    passages, seen = [], set()

    def read(page):
        until = time.monotonic() + PROGRESS_SECONDS
        while page <= index.total_pages:
            for paragraph in index.page(page):
                if paragraph.paragraph_id not in seen:
                    seen.add(paragraph.paragraph_id)
                    passages.extend(passages_of(paragraph))
            page += 1
            if time.monotonic() >= until:
                break
        return page

    page = 1
    try:
        while page <= index.total_pages:
            page = await run_in_threadpool(read, page)
            yield dict(type="progress", page=page - 1, total=index.total_pages)
        # Two steps: a stop while the terms are counted must not save them.
        kept = await run_in_threadpool(store.kept, language)
        candidates = await run_in_threadpool(find_candidates, passages, kept)
        found, shown = await run_in_threadpool(store.save_scan, language, candidates)
    except Exception as exc:
        if index.closed:
            message = "سند بسته شد. کتاب را دوباره باز کنید."
        elif isinstance(exc, (ValueError, RuntimeError)):
            message = str(exc)
        else:
            message = f"خواندن کتاب از صفحهٔ {page} ممکن نشد."
        yield dict(type="error", message=message)
        return
    yield dict(type="done", found=found, shown=shown)


# ─── Translations suggested by the model ─────────────────────

# Small enough that the user's own translation waits only a few seconds.
BATCH = 8
_SCRIPTS = {"fa": {"ARABIC"}, "ar": {"ARABIC"}, "ru": {"CYRILLIC"}, "zh": {"CJK"}}


def usable_suggestion(source, target, language):
    """The cleaned suggestion, or None. Small models mix scripts or return the term itself."""
    if not isinstance(target, str):
        return None
    target = one_line(target).lstrip("«»“”\"' ").rstrip("«»“”\"'.،, ")
    allowed = _SCRIPTS.get(language, set()) | {"LATIN"}
    # A small model may wrap its answer in a second JSON object.
    if not any(ch.isalpha() for ch in target) or len(target) > MAX_TARGET or re.search(r"[{}]", target):
        return None
    for word in re.findall(r"[^\W\d_]+", target):
        scripts = {unicodedata.name(ch, "?").split()[0] for ch in word}
        if len(scripts) > 1 or not scripts <= allowed:
            return None
    # Names and acronyms may stay as they are. An ordinary phrase may not.
    if language in _SCRIPTS and source == source.lower() and target.casefold() == source.casefold():
        return None
    return target


def _suggestion_error(exc):
    if isinstance(exc, (httpx.ConnectError, ollama.OllamaUnavailable)):
        message = "ارتباط با Ollama برقرار نشد. اجرای ollama serve را بررسی کنید."
    elif isinstance(exc, httpx.TimeoutException):
        message = "مهلت پاسخ مدل تمام شد. دوباره تلاش کنید یا مدل کوچک‌تری انتخاب کنید."
    else:
        message = str(exc) or "پیشنهاد معادل کامل نشد."
    return dict(type="error", message=message)


async def suggest_terms(store, language, model):
    """Fill the empty candidates. Each batch is saved on its own, so stopping keeps the finished ones."""
    def waiting():
        return [t for t in store.read(language) if t.state == "candidate" and not t.target]

    tried, missing = set(), []
    try:
        first = await run_in_threadpool(waiting)
        ids = {t.id for t in first}
        if first:
            model = await ollama._resolve_model(model)
            yield dict(type="progress", done=0, total=len(ids), terms=[], missing=[])
        while True:
            # Read again each time: the user may have worked on the next ones.
            batch = [t for t in await run_in_threadpool(waiting) if t.id in ids - tried][:BATCH]
            if not batch:
                break
            tried.update(t.id for t in batch)
            subject = await run_in_threadpool(store.storage.subject)
            answer = await ollama.suggest_translations(
                {f"t{i}": {"term": t.source, "example": t.example or ""} for i, t in enumerate(batch)},
                language, model, subject=subject)
            good = [(t, usable_suggestion(t.source, answer.get(f"t{i}"), language)) for i, t in enumerate(batch)]
            saved = await run_in_threadpool(store.save_suggestions, [(t.id, t.revision, v) for t, v in good if v])
            failed = [t.id for t, v in good if not v]
            missing += failed
            left = {t.id for t in await run_in_threadpool(waiting)} & ids - tried
            yield dict(type="progress", done=len(ids) - len(left), total=len(ids),
                       terms=[asdict(t) for t in saved], missing=failed)
    except Exception as exc:
        yield _suggestion_error(exc)
    else:
        yield dict(type="done", done=len(ids), total=len(ids), missing=missing)


async def suggest_term(source, text, language, model, subject=None):
    """One suggestion for the term in the form. Nothing is saved: the user edits and approves it.

    `text` is the paragraph the term was selected in. Its sentence shows the model the meaning.
    The user waits for this answer, so it goes before the background work. `target` is empty
    when the model wrote nothing usable.
    """
    try:
        text = one_line(text)
        place = re.search(re.escape(source), text, re.IGNORECASE)
        example = _example(text, place.start()) if place else ""
        model = await ollama._resolve_model(model)
        answer = await ollama.suggest_translations(
            {"t0": {"term": source, "example": example}}, language, model, background=False, subject=subject)
        yield dict(type="done", target=usable_suggestion(source, answer.get("t0"), language) or "")
    except Exception as exc:
        yield _suggestion_error(exc)
