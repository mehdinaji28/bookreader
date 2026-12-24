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
        self._pages = set()
        self._last_page = self._last_paragraph = None
        if state:
            if state["fingerprint"] != index.fingerprint:
                raise ValueError("Reading position belongs to another document")
            self._pages.update(state["pages"])
            self._last_page = state["last_page"]
            self._last_paragraph = state["last_paragraph"]

    def visit(self, page, paragraph_id=None):
        if not 1 <= page <= self.index.total_pages:
            raise ValueError("Page out of range")
        if paragraph_id and not any(p.paragraph_id == paragraph_id for p in self.index.page(page)):
            raise ValueError("Paragraph not on page")
        if self.index.storage:
            self.index.storage.visit(page, paragraph_id)
            return
        self._pages.add(page)
        self._last_page, self._last_paragraph = page, paragraph_id

    def summary(self):
        """One consistent read across all readers of the same extraction."""
        if self.index.storage:
            return self.index.storage.position(self.index.fingerprint, summary=True)
        total = self.index.total_pages
        return dict(last_page=self._last_page, last_paragraph_id=self._last_paragraph,
                    reading_percent=100 * len(self._pages) / total if total else None)

    @property
    def pages(self):
        if self.index.storage:
            return set(self.snapshot()["pages"])
        return self._pages

    @property
    def last_page(self):
        return self.summary()["last_page"]

    @property
    def last_paragraph(self):
        return self.summary()["last_paragraph_id"]

    @property
    def percent(self):
        return self.summary()["reading_percent"]

    def snapshot(self):
        if self.index.storage:
            return self.index.storage.position(self.index.fingerprint)
        return {"fingerprint": self.index.fingerprint, "pages": sorted(self._pages),
                "last_page": self._last_page, "last_paragraph": self._last_paragraph}
