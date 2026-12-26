from datetime import datetime
from pydantic import BaseModel, Field, StrictInt
from typing import Optional, Literal


class ReadingPosition(BaseModel):
    page: int
    paragraph_id: str | None = None


class SubjectRequest(BaseModel):
    subject: str | None  # None clears it


class ParagraphRequest(BaseModel):
    page: int | None = None
    paragraph_id: str | None = None
    target_lang: str = "fa"
    model: str | None = None
    action: Literal["start", "resume", "restart"] = "start"
    expected_revisions: dict[str, StrictInt] = Field(default_factory=dict)
    background: bool = False


class VersionRequest(BaseModel):
    target_lang: str = "fa"
    model: str | None = None
    action: Literal["edit", "refine", "undo"]
    revision: int
    text: str = ""


class TermRequest(BaseModel):
    source: str
    target: str
    target_lang: str = "fa"
    state: Literal["candidate", "approved", "rejected"] = "approved"


class TermScan(BaseModel):
    target_lang: str = "fa"


class TermSuggest(BaseModel):
    target_lang: str = "fa"
    model: str | None = None  # None: DEFAULT_MODEL from backend/.env


class TermTranslate(TermSuggest):
    source: str
    text: str = ""  # the paragraph the term was selected in


class TermChange(BaseModel):
    action: Literal["approve", "save", "reject", "restore"]
    revision: StrictInt
    target: str | None = None


class TranslateRequest(BaseModel):
    text: str
    source_lang: str = "auto"
    target_lang: str = "fa"
    model: Optional[str] = None  # None: DEFAULT_MODEL from backend/.env
    prev_context: Optional[str] = None
    next_context: Optional[str] = None
    partial: Optional[str] = None
    background: bool = False

class RefineRequest(BaseModel):
    original_text: str
    current_translation: str
    target_lang: str = "fa"
    model: Optional[str] = None  # None: DEFAULT_MODEL from backend/.env

class ChatRequest(BaseModel):
    selected_text: str
    question: str
    context: Optional[str] = None
    model: Optional[str] = None  # None: DEFAULT_MODEL from backend/.env

class WarmRequest(BaseModel):
    model: Optional[str] = None  # None: DEFAULT_MODEL from backend/.env

class PageRequest(BaseModel):
    document_id: str
    page_number: int

class TranslateResponse(BaseModel):
    translated_text: str
    source_lang: str
    target_lang: str

class ChatResponse(BaseModel):
    answer: str

class DocumentInfo(BaseModel):
    reading_percent: float | None = None
    last_page: int | None = None
    last_paragraph_id: str | None = None
    subject: str | None = None
    document_id: str
    filename: str
    total_pages: int
    file_type: str


class LibraryBook(DocumentInfo):
    book_id: int
    total_pages: int | None
    opened_at: datetime
    translation_percent: float | None
