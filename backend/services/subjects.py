"""What a book can be about, and how the model is told."""
import re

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


def _capitals(word):
    """The capital letters of GPUs, mRNA, U.S. and H2O, "" for a word with other letters."""
    letters = "".join(filter(str.isalpha, word))
    if len(letters) > 2 and letters[-1] == "s":
        letters = letters[:-1]
    if len(letters) > 3 and letters[0].islower():
        letters = letters[1:]
    return letters if letters.isupper() else ""


def has_acronym(text):
    """Whether a word of two to six capitals stands in the text, but not as part of a heading in capitals."""
    for run in _RUN.findall(text):
        capitals = [_capitals(word) for word in run.split(" ")]
        for i, letters in enumerate(capitals):
            around = capitals[max(0, i - 2):i + 3]
            heading = any(len(c) > 6 for c in capitals[max(0, i - 1):i + 2]) or any(
                all(around[j:j + 3]) for j in range(len(around) - 2))
            if 2 <= len(letters) <= 6 and not heading and not _CHAPTER.fullmatch(letters):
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
