"""
Local Translate Tool - Backend API
ابزار ترجمه لوکال با Ollama
"""
import uuid
import shutil
import os
from pathlib import Path

import httpx
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from models.schemas import (
    TranslateRequest, RefineRequest, ChatRequest,
    TranslateResponse, ChatResponse, DocumentInfo,
)
from services import ollama_service, pdf_service, docx_service, epub_service

# ─── App Setup ────────────────────────────────────────────────

app = FastAPI(title="Local Translate Tool", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://localhost:3000", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

UPLOAD_DIR = Path("uploads")
UPLOAD_DIR.mkdir(exist_ok=True)

# نگهداری اطلاعات فایل‌های آپلود‌شده در حافظه
documents: dict = {}

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".epub"}


# ─── 4.2  Upload ──────────────────────────────────────────────

@app.post("/api/upload", response_model=DocumentInfo)
async def upload_document(file: UploadFile = File(...)):
    """آپلود فایل PDF / DOCX / EPUB"""
    ext = Path(file.filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise HTTPException(400, f"Unsupported file type: {ext}. Supported: {SUPPORTED_EXTENSIONS}")

    doc_id = str(uuid.uuid4())
    save_path = UPLOAD_DIR / f"{doc_id}{ext}"

    # ذخیره فایل روی دیسک
    with open(save_path, "wb") as f:
        shutil.copyfileobj(file.file, f)

    # استخراج اطلاعات سند
    try:
        if ext == ".pdf":
            info = pdf_service.get_pdf_info(str(save_path))
        elif ext == ".docx":
            info = docx_service.get_docx_info(str(save_path))
        elif ext == ".epub":
            info = epub_service.get_epub_info(str(save_path))
    except Exception as e:
        os.remove(save_path)
        raise HTTPException(500, f"Error reading file: {e}")

    documents[doc_id] = {
        "path": str(save_path),
        "filename": file.filename,
        "type": ext.lstrip("."),
        **info,
    }

    return DocumentInfo(
        document_id=doc_id,
        filename=file.filename,
        total_pages=info["total_pages"],
        file_type=ext.lstrip("."),
    )


# ─── 4.3  Document Info ──────────────────────────────────────

@app.get("/api/document/{doc_id}/info", response_model=DocumentInfo)
async def get_document_info(doc_id: str):
    """اطلاعات سند آپلود‌شده"""
    if doc_id not in documents:
        raise HTTPException(404, "Document not found")
    doc = documents[doc_id]
    return DocumentInfo(
        document_id=doc_id,
        filename=doc["filename"],
        total_pages=doc["total_pages"],
        file_type=doc["type"],
    )


# ─── 4.4  Page Content ───────────────────────────────────────

@app.get("/api/document/{doc_id}/page/{page_num}")
async def get_page_content(doc_id: str, page_num: int, text_only: bool = False):
    """محتوای یک صفحه: متن + تصویر (فقط برای PDF، مگر اینکه text_only فعال باشد)"""
    if doc_id not in documents:
        raise HTTPException(404, "Document not found")

    doc = documents[doc_id]
    file_path = doc["path"]
    file_type = doc["type"]

    try:
        if file_type == "pdf":
            text = pdf_service.get_pdf_page_text(file_path, page_num)
            image_b64 = None if text_only else pdf_service.get_pdf_page_image(file_path, page_num)
            return {"text": text, "image": image_b64, "page": page_num}

        elif file_type == "docx":
            text = docx_service.get_docx_page_text(file_path, page_num)
            return {"text": text, "image": None, "page": page_num}

        elif file_type == "epub":
            text = epub_service.get_epub_page_text(file_path, page_num)
            return {"text": text, "image": None, "page": page_num}

    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"Error reading page: {e}")


# ─── 4.5  Translate ──────────────────────────────────────────

@app.post("/api/translate", response_model=TranslateResponse)
async def translate(req: TranslateRequest):
    """ترجمه یک متن"""
    if not req.text.strip():
        raise HTTPException(400, "Text cannot be empty")
    try:
        translated = await ollama_service.translate_text(
            req.text,
            req.target_lang,
            req.model,
            prev_context=req.prev_context or "",
            next_context=req.next_context or "",
        )
        return TranslateResponse(
            translated_text=translated,
            source_lang=req.source_lang,
            target_lang=req.target_lang,
        )
    except httpx.ConnectError:
        raise HTTPException(503, "Cannot connect to Ollama. Is it running? (ollama serve)")
    except Exception as e:
        raise HTTPException(500, f"Translation error: {e}")


# ─── 4.6  Translate Stream ───────────────────────────────────

@app.post("/api/translate/stream")
async def translate_stream(req: TranslateRequest):
    """ترجمه استریمی - توکن به توکن"""
    if not req.text.strip():
        raise HTTPException(400, "Text cannot be empty")

    async def generate():
        try:
            async for token in ollama_service.stream_translate(
                req.text,
                req.target_lang,
                req.model,
                prev_context=req.prev_context or "",
                next_context=req.next_context or "",
            ):
                yield token
        except httpx.ConnectError:
            yield "\n\n❌ خطا: ارتباط با Ollama برقرار نشد. مطمئن شوید Ollama در حال اجراست."
        except Exception as e:
            yield f"\n\n❌ خطا در استریم ترجمه: {e}"

    return StreamingResponse(generate(), media_type="text/plain; charset=utf-8")


# ─── 4.7  Chat ───────────────────────────────────────────────

@app.post("/api/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    """چت با AI بر اساس متن انتخاب‌شده"""
    if not req.selected_text.strip():
        raise HTTPException(400, "Selected text cannot be empty")
    if not req.question.strip():
        raise HTTPException(400, "Question cannot be empty")
    try:
        answer = await ollama_service.chat_with_context(
            req.selected_text, req.question, req.context or "", req.model,
        )
        return ChatResponse(answer=answer)
    except httpx.ConnectError:
        raise HTTPException(503, "Cannot connect to Ollama. Is it running?")
    except Exception as e:
        raise HTTPException(500, f"Chat error: {e}")


@app.post("/api/translate/refine", response_model=TranslateResponse)
async def refine(req: RefineRequest):
    """بهبود و بازنویسی ترجمه فعلی"""
    if not req.current_translation.strip():
        raise HTTPException(400, "Current translation cannot be empty")
    try:
        refined = await ollama_service.refine_translation(
            req.original_text, req.current_translation, req.target_lang, req.model
        )
        return TranslateResponse(
            translated_text=refined,
            source_lang="auto",
            target_lang=req.target_lang,
        )
    except httpx.ConnectError:
        raise HTTPException(503, "Cannot connect to Ollama. Is it running?")
    except Exception as e:
        raise HTTPException(500, f"Refinement error: {e}")


# ─── 4.8  List Models & Languages ────────────────────────────

@app.get("/api/languages")
async def get_languages():
    """لیست زبان‌های پشتیبانی‌شده"""
    return {"languages": ollama_service.SUPPORTED_LANGUAGES}


@app.get("/api/models")
async def get_models():
    """لیست مدل‌های نصب‌شده در Ollama"""
    models = await ollama_service.list_models()
    return {"models": models}


@app.get("/api/health")
async def health():
    """بررسی سلامت سرور"""
    return {"status": "ok"}
