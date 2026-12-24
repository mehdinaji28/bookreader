"""
Local Translate Tool - Backend API
ابزار ترجمه لوکال با Ollama
"""
import json
import uuid
from contextlib import contextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

import config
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

# Always backend/uploads, whichever folder the server is started from.
# The folder is created on the first upload, not at import.
UPLOAD_DIR = Path(__file__).resolve().parent / "uploads"
MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB

# نگهداری اطلاعات فایل‌های آپلود‌شده در حافظه
documents: dict = {}

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".epub"}

OLLAMA_DOWN = "ارتباط با Ollama برقرار نشد. مطمئن شوید Ollama در حال اجراست (ollama serve)."



def ollama_timeout(seconds: float) -> str:
    return (
        f"Ollama در {seconds:g} ثانیه جواب نداد. شاید مدل هنوز در حال بارگذاری است "
        "یا برای این GPU سنگین است؛ دوباره امتحان کنید یا مدل کوچک‌تری انتخاب کنید."
    )


@contextmanager
def ollama_errors(action: str):
    """Turn Ollama failures into clear HTTP errors the UI can show.

    missing model -> 400, Ollama not reachable -> 503, anything else -> 500.
    """
    try:
        yield
    except HTTPException:
        raise
    except ollama_service.ModelNotFound as e:
        raise HTTPException(400, str(e))
    except (ollama_service.OllamaUnavailable, httpx.ConnectError):
        raise HTTPException(503, OLLAMA_DOWN)
    except httpx.TimeoutException:
        # str() of an httpx timeout is often empty, so say what happened
        raise HTTPException(504, ollama_timeout(ollama_service.GENERATE_TIMEOUT))
    except Exception as e:
        raise HTTPException(500, f"{action} error: {e}")


# ─── 4.2  Upload ──────────────────────────────────────────────

@app.post("/api/upload", response_model=DocumentInfo)
async def upload_document(file: UploadFile = File(...)):
    """آپلود فایل PDF / DOCX / EPUB"""
    ext = Path(file.filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise HTTPException(400, f"Unsupported file type: {ext}. Supported: {SUPPORTED_EXTENSIONS}")

    doc_id = str(uuid.uuid4())
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    save_path = UPLOAD_DIR / f"{doc_id}{ext}"

    # Saving and parsing are slow, blocking work: they run in a worker
    # thread (run_in_threadpool) so the server keeps answering other requests.
    saved = await run_in_threadpool(_save_upload, file.file, save_path)
    if not saved:
        limit_mb = MAX_UPLOAD_BYTES / (1024 * 1024)
        raise HTTPException(413, f"فایل بزرگ‌تر از سقف مجاز است ({limit_mb:g} MB).")

    # استخراج اطلاعات سند
    try:
        info = await run_in_threadpool(_read_document, str(save_path), ext)
    except Exception as e:
        save_path.unlink(missing_ok=True)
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


def _save_upload(source, save_path: Path) -> bool:
    """Copy the upload to disk in 1 MB chunks. False (and no file) if it is too large."""
    written = 0
    with open(save_path, "wb") as f:
        while chunk := source.read(1024 * 1024):
            written += len(chunk)
            if written > MAX_UPLOAD_BYTES:
                break
            f.write(chunk)
    if written > MAX_UPLOAD_BYTES:
        save_path.unlink(missing_ok=True)
        return False
    return True


def _read_document(path: str, ext: str) -> dict:
    """Page count and, for DOCX and EPUB, every page's text, parsed once.

    A PDF is read page by page from the file (it is fast and has images);
    DOCX and EPUB pages are kept in memory so the file is not parsed again.
    """
    if ext == ".pdf":
        return {**pdf_service.get_pdf_info(path), "page_cache": pdf_service.PageCache()}
    if ext == ".docx":
        pages = docx_service.load_docx_pages(path)
    else:
        pages = epub_service.load_epub_pages(path)
    return {"total_pages": len(pages), "pages": pages}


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


@app.delete("/api/document/{doc_id}")
async def delete_document(doc_id: str):
    """Delete an uploaded document: its file on disk and its record in memory.

    Only when the user asks (delete button); nothing is ever deleted automatically.
    After a server restart (--reload) the record is gone from memory, but the
    file can still be on disk: it is found by its id and deleted too.
    """
    path = _upload_path(doc_id)
    if path is None:
        raise HTTPException(404, "Document not found")

    # Delete the file first and forget the record only after that worked, so a
    # failed delete (on Windows, a file still open elsewhere) can be retried.
    try:
        await run_in_threadpool(_delete_file, path, documents.get(doc_id))
    except OSError as e:
        raise HTTPException(
            409, f"فایل الان قابل حذف نیست (شاید هنوز در حال خواندن است). کمی بعد دوباره امتحان کنید. ({e})"
        )
    documents.pop(doc_id, None)
    return {"deleted": doc_id}


def _delete_file(path: Path, doc: dict | None):
    if doc and doc["type"] == "pdf":
        with pdf_service.pdf_lock:
            path.unlink(missing_ok=True)
            doc["page_cache"].clear()
    else:
        path.unlink(missing_ok=True)


def _upload_path(doc_id: str) -> Path | None:
    """The file of this document, or None if there is none.

    For an id that is not in memory, only a real UUID is looked up, and only as
    UPLOAD_DIR/<uuid>.<pdf|docx|epub>, so no other file can ever be touched.
    """
    if doc_id in documents:
        return Path(documents[doc_id]["path"])
    try:
        canonical = str(uuid.UUID(doc_id))
    except ValueError:
        return None
    if canonical != doc_id:
        return None
    for ext in SUPPORTED_EXTENSIONS:
        candidate = UPLOAD_DIR / f"{doc_id}{ext}"
        if candidate.exists():
            return candidate
    return None


# ─── 4.4  Page Content ───────────────────────────────────────

@app.get("/api/document/{doc_id}/page/{page_num}")
async def get_page_content(doc_id: str, page_num: int, text_only: bool = False):
    """محتوای یک صفحه: متن + تصویر (فقط برای PDF، مگر اینکه text_only فعال باشد)"""
    if doc_id not in documents:
        raise HTTPException(404, "Document not found")

    doc = documents[doc_id]
    try:
        return await run_in_threadpool(_read_page, doc, page_num, text_only)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"Error reading page: {e}")


def _read_page(doc: dict, page_num: int, text_only: bool) -> dict:
    """Text (and for a PDF, the image) of one page. ValueError if out of range."""
    if doc["type"] == "pdf":
        with pdf_service.pdf_lock:
            text = pdf_service.get_pdf_page_text(
                doc["path"], page_num, doc["profile"], doc["page_cache"]
            )
            image_b64 = None if text_only else pdf_service.get_pdf_page_image(doc["path"], page_num)
        return {"text": text, "image": image_b64, "page": page_num}

    pages = doc["pages"]
    if page_num < 1 or page_num > len(pages):
        raise ValueError(f"Page {page_num} out of range (1-{len(pages)})")
    return {"text": pages[page_num - 1], "image": None, "page": page_num}


# ─── 4.5  Translate ──────────────────────────────────────────

@app.post("/api/translate", response_model=TranslateResponse)
async def translate(req: TranslateRequest):
    """ترجمه یک متن"""
    if not req.text.strip():
        raise HTTPException(400, "Text cannot be empty")
    with ollama_errors("Translation"):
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


# ─── 4.6  Translate Stream ───────────────────────────────────

@app.post("/api/translate/stream")
async def translate_stream(req: TranslateRequest):
    """ترجمه استریمی - توکن به توکن"""
    if not req.text.strip():
        raise HTTPException(400, "Text cannot be empty")

    # Check the model before the stream starts: once StreamingResponse has
    # sent its 200 header, an error can only arrive as an event.
    with ollama_errors("Translation"):
        model = await ollama_service._resolve_model(req.model)

    # NDJSON: one JSON object per line, so an error never mixes with the text.
    #   {"type": "token", "text": "..."}   a piece of the translation
    #   {"type": "error", "message": "..."} the stream failed; no "done" follows
    #   {"type": "done"}                   the translation is complete
    def event(**fields) -> str:
        return json.dumps(fields, ensure_ascii=False) + "\n"

    async def generate():
        try:
            async for token in ollama_service.stream_translate(
                req.text,
                req.target_lang,
                model,
                prev_context=req.prev_context or "",
                next_context=req.next_context or "",
                partial=req.partial or "",
            ):
                yield event(type="token", text=token)
        except (httpx.ConnectError, ollama_service.OllamaUnavailable):
            yield event(type="error", message=OLLAMA_DOWN)
        except httpx.TimeoutException:
            yield event(type="error", message=ollama_timeout(ollama_service.STREAM_TIMEOUT))
        except Exception as e:
            yield event(type="error", message=f"خطا در استریم ترجمه: {e}")
            return
        else:
            yield event(type="done")

    return StreamingResponse(generate(), media_type="application/x-ndjson")


# ─── 4.7  Chat ───────────────────────────────────────────────

@app.post("/api/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    """چت با AI بر اساس متن انتخاب‌شده"""
    if not req.selected_text.strip():
        raise HTTPException(400, "Selected text cannot be empty")
    if not req.question.strip():
        raise HTTPException(400, "Question cannot be empty")
    with ollama_errors("Chat"):
        answer = await ollama_service.chat_with_context(
            req.selected_text, req.question, req.context or "", req.model,
        )
        return ChatResponse(answer=answer)


@app.post("/api/translate/refine", response_model=TranslateResponse)
async def refine(req: RefineRequest):
    """بهبود و بازنویسی ترجمه فعلی"""
    if not req.current_translation.strip():
        raise HTTPException(400, "Current translation cannot be empty")
    with ollama_errors("Refinement"):
        refined = await ollama_service.refine_translation(
            req.original_text, req.current_translation, req.target_lang, req.model
        )
        return TranslateResponse(
            translated_text=refined,
            source_lang="auto",
            target_lang=req.target_lang,
        )


# ─── 4.8  List Models & Languages ────────────────────────────

@app.get("/api/languages")
async def get_languages():
    """لیست زبان‌های پشتیبانی‌شده"""
    return {"languages": ollama_service.SUPPORTED_LANGUAGES}


@app.get("/api/models")
async def get_models():
    """لیست مدل‌های نصب‌شده در Ollama"""
    with ollama_errors("Model list"):
        models = await ollama_service.list_models()
    return {"models": models, "default": config.default_model()}


@app.get("/api/health")
async def health():
    """بررسی سلامت سرور"""
    return {"status": "ok"}
