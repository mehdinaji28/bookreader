"""Read the catalog without opening files or loading paragraph text."""
from sqlalchemy import select, func, case

from .documents import DocumentStore
from .models import Book, Upload, Structure
from .translations import SQLiteRepository
from services.paragraph_index import PDF_STRUCTURE_VERSION
from services.paragraphs import STRUCTURE_VERSION


def list_books(db, language):
    version = case((Book.format == "pdf", PDF_STRUCTURE_VERSION), else_=STRUCTURE_VERSION)
    copies = (select(Upload.book_id, func.min(Upload.doc_id).label("key"))
              .group_by(Upload.book_id).subquery())
    query = (select(Book, copies.c.key, Structure)
             .join(copies, copies.c.book_id == Book.id)
             .outerjoin(Structure, (Structure.book_id == Book.id) &
                        (Structure.structure_version == version))
             .order_by(Book.opened_at.desc(), Book.id.desc()))
    result = []
    with db.session() as session:
        for book, key, structure in session.execute(query):
            item = dict(book_id=book.id, document_id=key, filename=book.name, file_type=book.format,
                        opened_at=book.opened_at, subject=book.subject, total_pages=None, translation_percent=None)
            if structure:
                store = DocumentStore(db, book.id, structure.id)
                item.update(store._position(session, book.fingerprint, summary=True))
                item["total_pages"] = structure.total_pages
                item["translation_percent"] = SQLiteRepository.coverage_in(
                    session, structure.id, language, structure.total_pages)[2]
            result.append(item)
    return result


def registered_copies(db, key):
    with db.session() as session:
        copy = session.get(Upload, key)
        if not copy:
            return None
        book = session.get(Book, copy.book_id)
        copies = session.execute(select(Upload.doc_id, Upload.extension)
                                 .filter_by(book_id=book.id)
                                 .order_by((Upload.doc_id == key).desc())).all()
        return book.name, book.fingerprint, copies
