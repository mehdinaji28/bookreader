from pydantic import BaseModel
from typing import Optional

class TranslateRequest(BaseModel):
    text: str
    source_lang: str = "auto"
    target_lang: str = "fa"
    model: str = "gemma4:latest"
    prev_context: Optional[str] = None
    next_context: Optional[str] = None

class RefineRequest(BaseModel):
    original_text: str
    current_translation: str
    target_lang: str = "fa"
    model: str = "gemma4:latest"

class ChatRequest(BaseModel):
    selected_text: str
    question: str
    context: Optional[str] = None
    model: str = "gemma4:latest"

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
    document_id: str
    filename: str
    total_pages: int
    file_type: str
