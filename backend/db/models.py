"""Database rows. Domain objects stay independent of SQLAlchemy."""
from datetime import datetime

from sqlalchemy import (Boolean, CheckConstraint, ForeignKey, ForeignKeyConstraint,
                        Index, JSON, UniqueConstraint, func)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Book(Base):
    __tablename__ = "books"
    id: Mapped[int] = mapped_column(primary_key=True)
    fingerprint: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    format: Mapped[str]
    opened_at: Mapped[datetime] = mapped_column(server_default=func.current_timestamp())
    subject: Mapped[str | None]  # a key of services/subjects.py, None: not chosen


class Upload(Base):
    __tablename__ = "uploads"
    doc_id: Mapped[str] = mapped_column(primary_key=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id", ondelete="CASCADE"), index=True)
    extension: Mapped[str]


class Structure(Base):
    __tablename__ = "structures"
    # A late worker must never address a new extraction through a deleted row id.
    __table_args__ = (UniqueConstraint("book_id", "structure_version", name="uq_structure"),
                      {"sqlite_autoincrement": True})
    id: Mapped[int] = mapped_column(primary_key=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id", ondelete="CASCADE"))
    structure_version: Mapped[int]
    total_pages: Mapped[int]
    last_page: Mapped[int | None]
    last_paragraph_id: Mapped[str | None]


class Page(Base):
    __tablename__ = "pages"
    __table_args__ = (CheckConstraint("page > 0", name="positive_page"),)
    structure_id: Mapped[int] = mapped_column(ForeignKey("structures.id", ondelete="CASCADE"), primary_key=True)
    page: Mapped[int] = mapped_column(primary_key=True)
    indexed: Mapped[bool] = mapped_column(Boolean, default=False)
    visited: Mapped[bool] = mapped_column(Boolean, default=False)


class StoredParagraph(Base):
    __tablename__ = "paragraphs"
    __table_args__ = (UniqueConstraint("structure_id", "paragraph_id", name="uq_structure_paragraph"),)
    paragraph_id: Mapped[str] = mapped_column(primary_key=True)
    structure_id: Mapped[int] = mapped_column(ForeignKey("structures.id", ondelete="CASCADE"))
    anchor: Mapped[list] = mapped_column(JSON)
    content_hash: Mapped[str]
    text: Mapped[str]
    kind: Mapped[str]
    translatable: Mapped[bool]
    table_json: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))


class Piece(Base):
    __tablename__ = "paragraph_sources"
    __table_args__ = (
        ForeignKeyConstraint(["structure_id", "paragraph_id"],
                             ["paragraphs.structure_id", "paragraphs.paragraph_id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["structure_id", "page"], ["pages.structure_id", "pages.page"], ondelete="CASCADE"),
        CheckConstraint('start >= 0 AND "end" > start', name="valid_offsets"),
        Index("ix_page_order", "structure_id", "page", "block", "start"),
    )
    paragraph_id: Mapped[str] = mapped_column(primary_key=True)
    ordinal: Mapped[int] = mapped_column(primary_key=True)
    structure_id: Mapped[int]
    page: Mapped[int]
    block: Mapped[int]
    start: Mapped[int]
    end: Mapped[int]


class Translation(Base):
    __tablename__ = "translations"
    __table_args__ = (
        CheckConstraint("state IN ('queued','translating','completed','stopped','failed')", name="valid_state"),
        CheckConstraint("kind IN ('raw','edited','refined')", name="valid_kind"),
    )
    paragraph_id: Mapped[str] = mapped_column(ForeignKey("paragraphs.paragraph_id", ondelete="CASCADE"),
                                             primary_key=True)
    target_language: Mapped[str] = mapped_column(primary_key=True)
    revision: Mapped[int]
    state: Mapped[str]
    text: Mapped[str | None]
    kind: Mapped[str | None]
    model: Mapped[str | None]
    prompt_version: Mapped[str | None]
    settings: Mapped[list | None] = mapped_column(JSON(none_as_null=True))
    cells: Mapped[list | None] = mapped_column(JSON(none_as_null=True))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.current_timestamp(),
                                                 onupdate=func.current_timestamp())
    partial: Mapped[str | None]
    attempt: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))


class Term(Base):
    """A name or phrase of a book and its translation in one target language."""
    __tablename__ = "terms"
    # Ids are never reused: a late request must not change another term.
    __table_args__ = (
        UniqueConstraint("book_id", "target_language", "key", name="uq_term"),
        CheckConstraint("state IN ('candidate','approved','rejected')", name="valid_term_state"),
        CheckConstraint("origin IN ('found','manual')", name="valid_origin"),
        {"sqlite_autoincrement": True},
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id", ondelete="CASCADE"))
    target_language: Mapped[str]
    source: Mapped[str]
    key: Mapped[str]
    target: Mapped[str] = mapped_column(default="")
    # The translation came from the model and the user has not touched it yet.
    suggested: Mapped[bool] = mapped_column(Boolean, default=False)
    state: Mapped[str]
    origin: Mapped[str]
    # Known only after the book was searched, so a manual term starts without them.
    count: Mapped[int | None]
    first_page: Mapped[int | None]
    example: Mapped[str | None]
    revision: Mapped[int]
