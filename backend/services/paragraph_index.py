"""One index per open document. Keep PDF addresses, not another cache of books."""
from . import pdf_service
from .paragraphs import Paragraph, Source, VirtualPages, STRUCTURE_VERSION

# Version 3 groups PDF table cells under one physical address.
# Version 4 reads coloured tables without rules and joins note markers to their word.
# Version 5 splits runs of white table rows and corrects where note markers are placed.
# Version 6 finds all shaded rows with one rule and raised labels by their baseline.
# Version 7 keeps narrow columns, boxes behind a row and merged cells of coloured tables.
# Version 8 keeps sparse table rows and a number above a title apart.
# Version 9 ignores table colours that do not match the columns of the text.
# DOCX and EPUB retain their original identities.
PDF_STRUCTURE_VERSION = 9


def _source(page, block):
    offset = 0
    for i in page.visible_indices:
        end = offset + len(page.blocks[i].clean_text)
        if i == block:
            return Source(page.page_number, i, offset, end)
        offset = end + 2
    raise ValueError("Missing linked block")


class ParagraphIndex:
    def __init__(self, fingerprint, total_pages, *, path=None, profile=None, cache=None,
                 virtual: VirtualPages | None = None):
        self.fingerprint = fingerprint
        self.version = STRUCTURE_VERSION if virtual is not None else PDF_STRUCTURE_VERSION
        self.storage = None
        self._stored = set()
        self.total_pages = total_pages
        self._pdf = (path, profile, cache)
        self._origins = {}
        self._virtual = {}
        self._visited = set()
        self._closed = False
        if virtual is not None:
            for p in virtual.paragraphs(fingerprint):
                self._remember(p)
                for n in dict.fromkeys(s.page for s in p.sources):
                    self._virtual.setdefault(n, []).append(p)
            self._visited.update(range(1, total_pages + 1))

    @property
    def closed(self):
        return self._closed

    @property
    def complete(self):
        return len(self._visited) == self.total_pages

    @property
    def ids(self):
        with pdf_service.pdf_lock:
            return tuple(sorted(self._origins, key=self._origins.get))

    def _remember(self, p):
        start = p.sources[0]
        self._origins[p.paragraph_id] = (start.page, start.block)

    def close(self):
        with pdf_service.pdf_lock:
            self._closed = True
            if self._pdf[2] is not None:
                self._pdf[2].clear()
            self._origins.clear()
            self._visited.clear()
            self._stored.clear()
            self._virtual.clear()

    def advance(self, cursor: int, count: int):
        """Index at most count pages and return the next 1-based position."""
        if cursor < 1 or count <= 0:
            raise ValueError("Invalid index range")
        for n in range(cursor, min(cursor + count, self.total_pages + 1)):
            if n not in (self._stored if self.storage else self._visited):
                self.page(n)
        return cursor + count if cursor + count <= self.total_pages else None

    def neighbors(self, paragraph):
        def adjacent(page, step):
            items = self.page(page)
            pos = items.index(paragraph) + step
            if 0 <= pos < len(items):
                return items[pos]
            if 1 <= page + step <= self.total_pages:
                nearby = self.page(page + step)
                if nearby:
                    return nearby[-1 if step < 0 else 0]
            return None

        return adjacent(paragraph.sources[0].page, -1), adjacent(paragraph.sources[-1].page, 1)

    def get(self, paragraph_id):
        with pdf_service.pdf_lock:
            origin = self._origins.get(paragraph_id)
        if origin:
            number = origin[0]
        elif self.storage and not self._closed:
            number = self.storage.origin(paragraph_id)
        else:
            raise KeyError(paragraph_id)
        for p in self.page(number):
            if p.paragraph_id == paragraph_id:
                return p
        raise KeyError(paragraph_id)

    def page(self, number):
        paragraphs = self._extract(number)
        if self.storage and number not in self._stored:
            self.storage.save_page(number, paragraphs)
            self._stored.add(number)
        return paragraphs

    def _extract(self, number: int) -> tuple[Paragraph, ...]:
        with pdf_service.pdf_lock:
            if self._closed or not 1 <= number <= self.total_pages:
                raise ValueError("Document closed or page out of range")
            if self._pdf[0] is None:
                return tuple(self._virtual.get(number, ()))
            path, profile, cache = self._pdf

            def load(n):
                return pdf_service.read_structure(path, n, profile, cache)

            page = load(number)
            paragraphs = []
            for block in page.visible_indices:
                linked = {number: page}
                # Follow only the boundary that belongs to this specific block.
                for step, edge, opposite, attr in ((-1, 0, -1, "continues_from_previous"),
                                                   (1, -1, 0, "continues_to_next")):
                    current, index = page, block
                    while index == current.visible_indices[edge] and (link := getattr(current, attr)):
                        n, index = link
                        if n != current.page_number + step or not 1 <= n <= self.total_pages:
                            raise ValueError("Invalid page link")
                        current = linked[n] = load(n)
                        if not current.visible_indices or index != current.visible_indices[opposite]:
                            raise ValueError("Invalid block link")
                logical = pdf_service.logical_paragraph(linked.values(), number, block)
                cells = page.blocks[block].cells
                sources = tuple(_source(linked[n], i) for n, i in logical.sources)
                p = Paragraph(self.fingerprint, ("pdf", *logical.sources[0]),
                              logical.text, sources, page.blocks[block].kind,
                              structure_version=self.version,
                              spans=tuple(page.blocks[block].table_spans.items()),
                              estimated_grid=page.blocks[block].estimated_grid,
                              cells=tuple(tuple(v or "" for v in row) for row in cells) if cells else None)
                self._remember(p)
                paragraphs.append(p)
            self._visited.add(number)
            return tuple(paragraphs)
