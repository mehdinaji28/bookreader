"""SQLAlchemy storage of one book's glossary."""
from dataclasses import dataclass, fields

from sqlalchemy import select

from services.glossary import Term, TermConflict, clean_source, clean_target, missing_terms, term_key
from services.table_translation import same_numbers
from .documents import DocumentStore
from .models import Piece, StoredParagraph, Structure, Term as Row, Translation

DUPLICATE = "این اصطلاح از قبل در فهرست هست."
CHANGED = "این اصطلاح در پنجرهٔ دیگری تغییر کرده است."
NO_TARGET = "برای تأیید، معادل را بنویسید."
# The most new terms one search puts in the list.
LIST_LIMIT = 150
# The most paragraphs shown under one term, and the most text of each.
PLACES = 50
PLACE_TEXT = 200


def _untouched(row):
    """A term of an earlier search that nobody has worked on."""
    return row.state == "candidate" and row.origin == "found" and not row.target and row.revision == 1


def _term(row):
    return Term(**{f.name: getattr(row, f.name) for f in fields(Term)})


@dataclass(frozen=True)
class Glossary:
    storage: DocumentStore

    def _check_book(self, session):
        # Book ids are reused after a deletion, structure ids are not.
        structure = session.get(Structure, self.storage.structure_id)
        if not structure or structure.book_id != self.storage.book_id:
            raise ValueError("سند حذف شده است.")

    def _rows(self, language):
        return select(Row).filter_by(book_id=self.storage.book_id, target_language=language)

    def read(self, language):
        """All terms, the most frequent first. Terms without a count come last."""
        with self.storage.db.session() as session:
            self._check_book(session)
            rows = session.scalars(self._rows(language).order_by(
                Row.count.desc().nulls_last(), Row.first_page, Row.id))
            return [_term(row) for row in rows]

    def mismatches(self, language):
        """{term id: {"count", "places"}} of the translated paragraphs without the approved translation."""
        approved = [term for term in self.read(language) if term.state == "approved"]
        if not approved:
            return {}
        query = (select(StoredParagraph.paragraph_id, StoredParagraph.text, StoredParagraph.table_json,
                        Translation.text, Translation.cells, Piece.page)
                 .join(Translation, Translation.paragraph_id == StoredParagraph.paragraph_id)
                 .join(Piece, Piece.paragraph_id == StoredParagraph.paragraph_id)
                 .where(StoredParagraph.structure_id == self.storage.structure_id, Piece.ordinal == 0,
                        Translation.target_language == language, Translation.text.is_not(None))
                 .order_by(Piece.page, Piece.block, Piece.start))
        with self.storage.db.session() as session:
            rows = session.execute(query).all()
        ids = {term.source: term.id for term in approved}
        pairs = [[pair for old, new in zip(table["cells"], cells) for pair in zip(old, new)] if table and cells
                 else [(source, text)] for _, source, table, text, cells, _ in rows]
        tables = [bool(table and cells) for _, _, table, _, cells, _ in rows]
        in_text = missing_terms((p for p, table in zip(pairs, tables) if not table), approved, language)
        # A table is translated without the terms that would change its numbers.
        in_tables = missing_terms((p for p, table in zip(pairs, tables) if table),
                                  list(filter(same_numbers, approved)), language)
        found = {}
        for (pid, _, _, text, _, page), table in zip(rows, tables):
            for name in next(in_tables if table else in_text):
                entry = found.setdefault(ids[name], {"count": 0, "places": []})
                entry["count"] += 1
                if len(entry["places"]) < PLACES:
                    entry["places"].append({"paragraph_id": pid, "page": page, "text": text[:PLACE_TEXT]})
        return found

    def add(self, language, source, target, state="approved"):
        """A term written by the user is approved: they chose its translation.

        Another state is for a candidate that a search deleted while the user worked on it.
        """
        source, target = clean_source(source), clean_target(target)
        if state == "approved" and not target:
            raise ValueError(NO_TARGET)
        with self.storage.db.session(write=True) as session:
            self._check_book(session)
            if found := session.scalar(self._rows(language).filter_by(key=term_key(source))):
                raise TermConflict(DUPLICATE, _term(found))
            row = Row(book_id=self.storage.book_id, target_language=language, source=source,
                      key=term_key(source), target=target, suggested=False, state=state,
                      origin="manual", revision=1)
            session.add(row)
            session.flush()
            return _term(row)

    def change(self, term_id, action, revision, target=None):
        """approve, save (keeps the state), reject or restore (back to the candidates)."""
        if target is not None:
            target = clean_target(target)
        with self.storage.db.session(write=True) as session:
            self._check_book(session)
            row = session.get(Row, term_id)
            if not row or row.book_id != self.storage.book_id:
                raise KeyError(term_id)
            if row.revision != revision:
                raise TermConflict(CHANGED, _term(row))
            if action in ("approve", "save") and target is not None:
                row.suggested = row.suggested and target == row.target
                row.target = target
            row.state = {"approve": "approved", "reject": "rejected",
                         "restore": "candidate"}.get(action, row.state)
            if row.state == "approved" and not row.target:
                raise ValueError(NO_TARGET)
            row.revision += 1
            return _term(row)

    def kept(self, language):
        """Terms that another search must keep."""
        with self.storage.db.session() as session:
            self._check_book(session)
            return [row.source for row in session.scalars(self._rows(language)) if not _untouched(row)]

    def save_scan(self, language, found):
        """Replace the untouched candidates and refresh the numbers of every other term.

        Returns how many terms wait for a decision, and how many of them are in the list.
        Numbers do not change a revision: they never conflict with the user's work.
        """
        with self.storage.db.session(write=True) as session:
            self._check_book(session)
            rows = {row.key: row for row in session.scalars(self._rows(language))}
            old = {key: row for key, row in rows.items() if _untouched(row)}
            waiting = sum(row.state == "candidate" for row in rows.values()) - len(old)
            new = [f for f in found if f.count and (term_key(f.source) in old or term_key(f.source) not in rows)]
            new.sort(key=lambda f: -f.count)
            listed = {term_key(f.source): f for f in new[:LIST_LIMIT]}
            for key, row in old.items():
                if key not in listed:
                    session.delete(row)
            for item in found:
                key = term_key(item.source)
                row = rows.get(key)
                if key in old and key not in listed:
                    continue
                if not row:
                    if key not in listed:
                        continue
                    row = Row(book_id=self.storage.book_id, target_language=language, source=item.source,
                              key=key, target="", suggested=False, state="candidate", origin="found", revision=1)
                    session.add(row)
                    rows[key] = row
                row.count, row.first_page, row.example = item.count or None, item.first_page, item.example
            return len(new) + waiting, len(listed) + waiting

    def save_suggestions(self, suggestions):
        """Save (id, revision, translation) of the terms that are still as the model saw them."""
        saved = []
        with self.storage.db.session(write=True) as session:
            self._check_book(session)
            for term_id, revision, target in suggestions:
                row = session.get(Row, term_id)
                if (row and row.book_id == self.storage.book_id and row.revision == revision
                        and row.state == "candidate" and not row.target):
                    row.target, row.suggested, row.revision = target, True, revision + 1
                    saved.append(_term(row))
        return saved
