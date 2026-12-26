"""What a book can be about, and how the model is told."""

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



def subject_sentence(key, language, *, prose=True):
    """What the prompt says about the subject, "" without one. It has no line break.

    `prose` is false for table cells and single terms.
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
    # English term in brackets more often than "the usual word".
    return (f" The book is about {name}. Give each word the meaning it has in that field, "
            f"and write the usual {language} word for it.")
