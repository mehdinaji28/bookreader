"""Portable reading position and separate translation coverage."""
from .translation_repository import TranslationKey


def translation_progress(index, versions, language):
    if hasattr(versions, "coverage"):
        return versions.coverage(language, index.total_pages)
    done = total = 0
    for pid in index.ids:
        p = index.get(pid)
        if not p.translatable:
            continue
        total += 1
        entry = versions.read(TranslationKey.for_paragraph(p, language))
        if entry.current is not None:
            done += 1
    return done, total, (100 * done / total if index.complete and total else None)


class ReadingProgress:
    def __init__(self, index, state=None):
        self.index = index
        self.pages = set()
        self.last_page = self.last_paragraph = None
        if state:
            if state["fingerprint"] != index.fingerprint:
                raise ValueError("Reading position belongs to another document")
            self.pages.update(state["pages"])
            self.last_page = state["last_page"]
            self.last_paragraph = state["last_paragraph"]

    def visit(self, page, paragraph_id=None):
        if not 1 <= page <= self.index.total_pages:
            raise ValueError("Page out of range")
        if paragraph_id and not any(p.paragraph_id == paragraph_id for p in self.index.page(page)):
            raise ValueError("Paragraph not on page")
        if self.index.storage:
            self.index.storage.visit(page, paragraph_id)
        self.pages.add(page)
        self.last_page, self.last_paragraph = page, paragraph_id

    @property
    def percent(self):
        return 100 * len(self.pages) / self.index.total_pages if self.index.total_pages else None

    def snapshot(self):
        return {"fingerprint": self.index.fingerprint, "pages": sorted(self.pages),
                "last_page": self.last_page, "last_paragraph": self.last_paragraph}
