"""What a book can be about, and how the model is told."""
from itertools import groupby
import re

from .paragraphs import SUPERSCRIPTS

# key: (name on the screen, name in the prompt). The database holds the key.
SUBJECTS = {
    "fiction": ("داستان", "a novel"),
    "psychology": ("روان‌شناسی", "psychology"),
    "ai": ("هوش مصنوعی و کامپیوتر", "artificial intelligence and computing"),
    "economics": ("اقتصاد و کسب‌وکار", "economics and business"),
    "history": ("تاریخ", "history"),
    "philosophy": ("فلسفه", "philosophy"),
    "medicine": ("پزشکی و سلامت", "medicine and health"),
    "science": ("علوم پایه", "the natural sciences"),
}

# Words of a line that follow each other with one space. GDP's and GPT-4 count as GDP and GPT.
_RUN = re.compile(r"[^\W_][\w.&/]*(?: [^\W_][\w.&/]*)*")
_CHAPTER = re.compile(r"[IVX]+")
_NOTES = re.compile(f"[{SUPERSCRIPTS}]")
# Short words of a heading in capitals, which WHO CDC FDA does not have.
_SMALL = set("THE OF AND TO IN FOR ON AT BY FROM WITH DER DIE DAS UND VON LE LA LES DES ET DU DE EL LOS LAS DEL Y VE "
             "И В НА".split())


def _capitals(word):
    """The capital letters of GPUs, mRNA, U.S. and H2O, "" for a word with other letters."""
    letters = "".join(filter(str.isalpha, word))
    if len(letters) > 2 and letters[-1] == "s":
        letters = letters[:-1]
    if len(letters) > 3 and letters[0].islower():
        letters = letters[1:]
    return letters if letters.isupper() else ""


def _is_heading(words):
    """Whether words in capitals that follow each other are a heading, and not acronyms side by side."""
    longer = [word for word in words if len(word) > 1]
    return any(len(word) > 6 for word in longer) or len(longer) > 2 and any(
        len(word) > 4 or word in _SMALL for word in longer)


def has_acronym(text):
    """Whether a word of two to six capitals stands in the text, but not as part of a heading in capitals."""
    for run in _RUN.findall(_NOTES.sub("", text)):
        capitals = [_capitals(word) for word in run.split(" ")]
        for together, words in groupby(capitals, key=bool):
            words = list(words)
            if together and not _is_heading(words) and any(
                    2 <= len(word) <= 6 and not _CHAPTER.fullmatch(word) for word in words):
                return True
    return False


def subject_sentence(key, language, text="", *, prose=True):
    """What the prompt says about the subject, "" without one. It has no line break.

    `text` is what will be translated. `prose` is false for table cells and single terms.
    """
    if key is None:
        return ""
    if key not in SUBJECTS:
        # Of a version with another list. "No subject" would change the translation silently.
        raise ValueError("موضوع این کتاب در فهرست این نسخه نیست. موضوع را دوباره انتخاب کنید.")
    name = SUBJECTS[key][1]
    if key == "fiction":
        # Measured with gemma4: asking for natural dialogue alone made the narrator colloquial too.
        return f" The book is {name}." + (
            f" Write the narration in standard written {language}, never colloquial. Only words that a "
            "character says aloud may be colloquial. Translate idioms by meaning." if prose else "")
    # Measured with gemma4: "use the terms of that field" gave a word-for-word translation with the
    # English term in brackets more often than "the usual word". It also wrote GDP and ETF out in
    # Persian. The rule against that is only sent with a text that needs it, because by itself it
    # made the model miss more words of the field.
    acronym = has_acronym(text)
    return (f" The book is about {name}. " + ("Copy every acronym unchanged. Give every other word" if acronym
                                              else "Give each word")
            + f" the meaning it has in that field, and write the usual {language} word for it"
            + (", except for names and identifiers." if acronym else "."))
