"""Persist extraction incrementally. Never infer identity from text alone."""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert

from .engine import Database
from .models import Book, Upload, Structure, Page, StoredParagraph, Piece


@dataclass(frozen=True)
class DocumentStore:
    db: Database
    book_id: int
    structure_id: int

    @classmethod
    def register(cls, db, doc_id, fingerprint, filename, ext, version, total, *, existing=False):
        with db.session(write=True) as session:
            book = session.scalar(select(Book).filter_by(fingerprint=fingerprint))
            if not book:
                book = Book(fingerprint=fingerprint, format=ext[1:], name=filename)
                session.add(book)
                session.flush()
            else:
                book.name = filename
            book.opened_at = datetime.now(timezone.utc).replace(tzinfo=None)
            structure = session.scalar(select(Structure).filter_by(
                book_id=book.id, structure_version=version))
            if not structure:
                structure = Structure(book_id=book.id, structure_version=version, total_pages=total)
                session.add(structure)
                session.flush()
            elif structure.total_pages != total:
                raise ValueError("تعداد صفحه‌ها با نسخهٔ ساختار سازگار نیست.")
            if existing:
                copy = session.get(Upload, doc_id)
                if not copy or copy.book_id != book.id or copy.extension != ext:
                    raise ValueError("کپی کتاب تغییر کرده است.")
            else:
                session.add(Upload(doc_id=doc_id, extension=ext, book_id=book.id))
            store = cls(db, book.id, structure.id)
            # A failed position read must roll back this upload and any book updates.
            return store, store._position(session, fingerprint, summary=True)

    def book(self, session):
        # Book ids are reused after a deletion, structure ids are not.
        structure = session.get(Structure, self.structure_id)
        if not structure or structure.book_id != self.book_id:
            raise ValueError("سند حذف شده است.")
        return session.get(Book, self.book_id)

    def subject(self):
        with self.db.session() as session:
            return self.book(session).subject

    def set_subject(self, key):
        with self.db.session(write=True) as session:
            self.book(session).subject = key

    def origin(self, paragraph_id):
        with self.db.session() as session:
            page = session.scalar(select(Piece.page).filter_by(
                structure_id=self.structure_id, paragraph_id=paragraph_id, ordinal=0))
            if page is None:
                raise KeyError(paragraph_id)
            return page

    def save_page(self, number, paragraphs):
        sid = self.structure_id
        ids = [p.paragraph_id for p in paragraphs]
        pages = {number} | {s.page for p in paragraphs for s in p.sources}
        with self.db.session(write=True) as session:
            session.execute(insert(Page).on_conflict_do_nothing(),
                            [{"structure_id": sid, "page": n} for n in pages])
            page = session.get(Page, (sid, number))
            if page.indexed:
                saved = set(session.scalars(select(Piece.paragraph_id).filter_by(structure_id=sid, page=number)))
                if saved != set(ids):
                    raise ValueError("ساختار صفحه تغییر کرده است.")
            existing = {p.paragraph_id: p for p in session.scalars(
                select(StoredParagraph).where(StoredParagraph.paragraph_id.in_(ids)))}
            pieces = {}
            if existing:
                for part in session.scalars(select(Piece).where(Piece.paragraph_id.in_(existing.keys()))
                                            .order_by(Piece.ordinal)):
                    pieces.setdefault(part.paragraph_id, []).append(
                        (part.page, part.block, part.start, part.end))
            new_parts = []
            for p in paragraphs:
                layout = None
                if p.cells is not None:
                    layout = {"cells": list(map(list, p.cells)),
                              "spans": {k: list(v) for k, v in p.spans},
                              "estimated_grid": p.estimated_grid}
                row = existing.get(p.paragraph_id)
                if row:
                    sources = [(s.page, s.block, s.start, s.end) for s in p.sources]
                    if (row.structure_id != sid or row.content_hash != p.content_hash
                            or row.kind != p.kind or row.table_json != layout
                            or pieces.get(p.paragraph_id) != sources):
                        raise ValueError("ساختار بند تغییر کرده است. نسخهٔ استخراج را بررسی کنید.")
                    # A rule about what needs translating may be newer than this row.
                    row.translatable = p.translatable
                    continue
                session.add(StoredParagraph(
                    paragraph_id=p.paragraph_id, structure_id=sid, anchor=list(p.anchor),
                    content_hash=p.content_hash, kind=p.kind, text=p.text,
                    translatable=p.translatable, table_json=layout))
                new_parts.extend(Piece(structure_id=sid, paragraph_id=p.paragraph_id,
                                       ordinal=i, **asdict(s)) for i, s in enumerate(p.sources))
            session.flush()
            session.add_all(new_parts)
            page.indexed = True

    def position(self, fingerprint, *, summary=False):
        with self.db.session() as session:
            return self._position(session, fingerprint, summary=summary)

    def _position(self, session, fingerprint, *, summary):
        structure = session.get(Structure, self.structure_id)
        if not structure:
            raise ValueError("سند حذف شده است.")
        visited = select(Page.page).filter_by(structure_id=self.structure_id, visited=True)
        page = structure.last_page
        if page and not session.scalar(visited.where(Page.page == page)):
            page = None
        pid = structure.last_paragraph_id
        if pid and not session.scalar(select(Piece.paragraph_id).filter_by(
                structure_id=self.structure_id, page=page, paragraph_id=pid)):
            pid = None
        if summary:
            count = session.scalar(select(func.count()).select_from(visited.subquery()))
            total = structure.total_pages
            return dict(last_page=page, last_paragraph_id=pid,
                        subject=session.get(Book, structure.book_id).subject,
                        reading_percent=100 * count / total if total else None)
        pages = session.scalars(visited.order_by(Page.page)).all()
        return dict(fingerprint=fingerprint, pages=pages, last_page=page, last_paragraph=pid)

    def visit(self, page, pid):
        with self.db.session(write=True) as session:
            structure = session.get(Structure, self.structure_id)
            if not structure:
                raise ValueError("سند حذف شده است.")
            session.execute(insert(Page).values(structure_id=self.structure_id, page=page, visited=True)
                            .on_conflict_do_update(index_elements=["structure_id", "page"],
                                                   set_={"visited": True}))
            structure.last_page, structure.last_paragraph_id = page, pid


def delete_book(db, doc_id, unlink_copy):
    """Keep registrations on IO failure. Retrying tolerates already missing copies."""
    with db.session(write=True) as session:
        upload = session.get(Upload, doc_id)
        if not upload:
            return []
        book = session.get(Book, upload.book_id)
        copies = session.scalars(select(Upload).filter_by(book_id=book.id)).all()
        for copy in copies:
            unlink_copy(copy.doc_id, copy.extension)
        session.delete(book)
        return [copy.doc_id for copy in copies]
