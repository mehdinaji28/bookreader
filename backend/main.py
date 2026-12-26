"""
Local Translate Tool - Backend API
ابزار ترجمه لوکال با Ollama
"""
import asyncio
import json
import hashlib
import uuid
from contextlib import contextmanager, aclosing, asynccontextmanager
from dataclasses import asdict
from pathlib import Path

import httpx
from fastapi import FastAPI, UploadFile, File, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse

import config
from db.library import list_books, registered_copies
from db.engine import Database, StorageError
from db.documents import DocumentStore, delete_book
from db.glossary import Glossary
from db.translations import SQLiteRepository
from models.schemas import (
    TranslateRequest, RefineRequest, ChatRequest,
    TranslateResponse, ChatResponse, DocumentInfo, LibraryBook,
    ParagraphRequest, VersionRequest, ReadingPosition, WarmRequest, SubjectRequest,
    TermRequest, TermChange, TermScan, TermSuggest, TermTranslate,
)
from services import ollama_service, pdf_service, docx_service, epub_service
from services.glossary import TermConflict, clean_source, scan_book, suggest_term, suggest_terms
from services.paragraph_index import ParagraphIndex
from services.translation_manager import TranslationManager
from services.paragraph_translation import ParagraphTranslation
from services.progress import ReadingProgress
from services.subjects import SUBJECTS

# ─── App Setup ────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(application):
    db = Database(DB_PATH)
    try:
        await run_in_threadpool(db.start)
        application.state.db = db
        application.state.catalog_lock = asyncio.Lock()
        yield
    finally:
        for doc in documents.values():
            doc["paragraphs"].close()
            doc["paragraph_index"].close()
        documents.clear()
        db.close()


app = FastAPI(title="Local Translate Tool", version="1.0.0", lifespan=lifespan)


@app.exception_handler(StorageError)
async def storage_error(request, exc):
    return JSONResponse(status_code=503, content={"detail": str(exc)})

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
DB_PATH = Path(__file__).resolve().parent / "data" / "memory.sqlite3"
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
    except (HTTPException, StorageError):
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
async def upload_document(file: UploadFile = File(...), recover: str | None = None):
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

    try:
        async with app.state.catalog_lock:
            if recover is not None:
                record = await run_in_threadpool(registered_copies, app.state.db, recover)
                if not record:
                    raise HTTPException(404, "کتاب حذف شده است.")
                if record[1] != saved or record[2][0][1] != ext:
                    raise HTTPException(409, "این فایل با کتاب انتخاب‌شده مطابقت ندارد.")
            return await _attach(doc_id, doc_id, save_path, ext, saved, Path(file.filename).name)
    except BaseException:
        save_path.unlink(missing_ok=True)
        raise


@app.get("/api/library", response_model=list[LibraryBook])
def library(language: str = "fa"):
    return list_books(app.state.db, language)


def _matches(path, expected):
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_UPLOAD_BYTES:
            return False
        digest = hashlib.sha256()
        with path.open("rb") as source:
            while chunk := source.read(1024 * 1024):
                digest.update(chunk)
        return digest.hexdigest() == expected
    except OSError:
        return False


@app.post("/api/library/{doc_id}/open", response_model=DocumentInfo)
async def open_book(doc_id: str):
    async with app.state.catalog_lock:
        record = await run_in_threadpool(registered_copies, app.state.db, doc_id)
        if not record:
            raise HTTPException(404, "کتاب حذف شده است.")
        name, fingerprint, copies = record
        for key, ext in copies:
            if ext not in SUPPORTED_EXTENSIONS or str(uuid.UUID(key)) != key:
                raise StorageError()
            path = UPLOAD_DIR / (key + ext)
            if await run_in_threadpool(_matches, path, fingerprint):
                return await _attach(str(uuid.uuid4()), key, path, ext, fingerprint, name)
        raise HTTPException(410, "کپی سالم کتاب پیدا نشد. همان فایل را دوباره انتخاب کنید.")


async def _attach(doc_id, copy_id, save_path, ext, saved, filename):
    # The catalog lock protects the file until this reader is registered.
    try:
        info = await run_in_threadpool(_read_document, str(save_path), ext)
        index = await run_in_threadpool(
            ParagraphIndex, saved, info["total_pages"], virtual=info.pop("virtual", None),
            path=str(save_path) if ext == ".pdf" else None,
            profile=info.get("profile"), cache=info.get("page_cache"),
        )
    except Exception:
        raise HTTPException(500, "خواندن فایل ممکن نشد. قالب و محتوای فایل را بررسی کنید.") from None
    try:
        storage, position = await run_in_threadpool(
            DocumentStore.register, app.state.db, copy_id, saved, filename,
            ext, index.version, index.total_pages, existing=doc_id != copy_id)
        index.storage = storage
    except ValueError as exc:
        index.close()
        raise HTTPException(409, str(exc)) from None
    except BaseException:
        index.close()
        raise
    repository = SQLiteRepository(storage)
    glossary = Glossary(storage)
    reader = ReadingProgress(index)
    shared = next((doc["translation_manager"].group for doc in documents.values()
                   if doc["storage"] == storage), None)
    manager = TranslationManager(repository, shared)
    documents[doc_id] = {
        "book_id": storage.book_id,
        "copy_id": copy_id,
        "storage": storage,
        "glossary": glossary,
        "translations": repository,
        "translation_manager": manager,
        "reader": reader,
        "paragraphs": ParagraphTranslation(index, manager, glossary),
        "document_fingerprint": saved,
        "paragraph_index": index,
        "path": str(save_path),
        "filename": filename,
        "type": ext.lstrip("."),
        **info,
    }

    return DocumentInfo(document_id=doc_id, filename=filename, **position,
                        total_pages=info["total_pages"], file_type=ext.lstrip("."))


def _save_upload(source, save_path: Path) -> str | None:
    """Hash while copying. Oversized files leave no file or fingerprint."""
    digest = hashlib.sha256()
    written = 0
    with open(save_path, "wb") as f:
        while chunk := source.read(1024 * 1024):
            written += len(chunk)
            if written > MAX_UPLOAD_BYTES:
                break
            digest.update(chunk)
            f.write(chunk)
    if written > MAX_UPLOAD_BYTES:
        save_path.unlink(missing_ok=True)
        return None
    return digest.hexdigest()


def _read_document(path: str, ext: str) -> dict:
    """Page count and, for DOCX and EPUB, every page's text, parsed once.

    A PDF is read page by page from the file (it is fast and has images);
    DOCX and EPUB pages are kept in memory so the file is not parsed again.
    """
    if ext == ".pdf":
        return {**pdf_service.get_pdf_info(path), "page_cache": pdf_service.PageCache()}
    if ext == ".docx":
        virtual = docx_service.read_docx(path)
    else:
        virtual = epub_service.read_epub(path)
    return {"total_pages": len(virtual.pages), "pages": virtual.pages, "virtual": virtual}


# ─── 4.3  Document Info ──────────────────────────────────────

@app.get("/api/document/{doc_id}/info", response_model=DocumentInfo)
async def get_document_info(doc_id: str):
    """اطلاعات سند آپلود‌شده"""
    if doc_id not in documents:
        raise HTTPException(404, "Document not found")
    doc = documents[doc_id]
    position = await run_in_threadpool(doc["reader"].summary)
    return DocumentInfo(
        document_id=doc_id,
        filename=doc["filename"],
        **position,
        total_pages=doc["total_pages"],
        file_type=doc["type"],
    )


@app.get("/api/subjects")
async def get_subjects():
    """The subjects a book can have, in the order of the menu."""
    return {"subjects": [{"key": key, "name": name} for key, (name, _) in SUBJECTS.items()]}


@app.post("/api/document/{doc_id}/subject")
async def set_subject(doc_id: str, req: SubjectRequest):
    storage = _session(doc_id)["storage"]
    if req.subject is not None and req.subject not in SUBJECTS:
        raise HTTPException(422, "این موضوع در فهرست نیست.")
    try:
        await run_in_threadpool(storage.set_subject, req.subject)
    except ValueError as exc:
        raise HTTPException(404, str(exc))
    return {"subject": req.subject}


@app.post("/api/document/{doc_id}/release")
async def release_document(doc_id: str):
    """Drop this reader's resources without deleting any files or translations."""
    doc = documents.pop(doc_id, None)
    if doc:
        await doc["paragraphs"].release()
        await run_in_threadpool(doc["paragraph_index"].close)
    return {"released": doc_id}


@app.delete("/api/document/{doc_id}")
async def delete_document(doc_id: str):
    """Explicit deletion covers only copies registered by this application."""
    removed = []

    def unlink_copy(key, extension):
        if str(uuid.UUID(key)) != key or extension not in SUPPORTED_EXTENSIONS:
            raise StorageError()
        path = UPLOAD_DIR / (key + extension)
        with pdf_service.pdf_lock:
            path.unlink(missing_ok=True)
        removed.append(key)

    async with app.state.catalog_lock:
        try:
            key = documents.get(doc_id, {}).get("copy_id", doc_id)
            copies = await run_in_threadpool(delete_book, app.state.db, key, unlink_copy)
            if not copies:
                raise HTTPException(404, "سند ثبت‌شده پیدا نشد.")
        except OSError:
            raise HTTPException(409, "حذف کامل نشد. فایل‌های باز را ببندید و دوباره تلاش کنید.")
        finally:
            # Even on partial failure, never serve an upload whose file is gone.
            for session_id, doc in list(documents.items()):
                if doc["copy_id"] in removed:
                    documents.pop(session_id)
                    doc["paragraphs"].close()
                    doc["paragraph_index"].close()
                    if "page_cache" in doc:
                        doc["page_cache"].clear()
    return {"deleted": doc_id}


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
    except Exception:
        raise HTTPException(500, "خواندن صفحه ممکن نشد.") from None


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

def _session(doc_id):
    if doc_id not in documents:
        raise HTTPException(404, "سند پیدا نشد.")
    return documents[doc_id]


async def _paragraph_target(service, language, page=None, pid=None):
    if language not in ollama_service.SUPPORTED_LANGUAGES or (page is None) == (pid is None):
        raise HTTPException(422, "زبان، بند یا شمارهٔ صفحه معتبر نیست.")
    try:
        if pid is not None:
            return (await run_in_threadpool(service.index.get, pid),)
        return await run_in_threadpool(service.index.page, page)
    except KeyError:
        raise HTTPException(404, "بند در این سند پیدا نشد.")
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/document/{doc_id}/page/{page_num}/paragraphs")
async def paragraph_rows(doc_id: str, page_num: int, target_lang: str = "fa"):
    doc = _session(doc_id)
    service = doc["paragraphs"]
    paragraphs = await _paragraph_target(service, target_lang, page=page_num)
    if doc["type"] == "pdf":
        structure = await run_in_threadpool(
            pdf_service.read_structure, doc["path"], page_num, doc["profile"], doc["page_cache"]
        )
        rows = await service.rows(page_num, paragraphs, target_lang, structure.clean_text)
        for row, paragraph in zip(rows, paragraphs, strict=True):
            if paragraph.kind == "table":
                block = structure.blocks[paragraph.sources[0].block]
                row["spans"] = block.table_spans
                row["estimated_grid"] = block.estimated_grid
                row["cells"] = paragraph.cells
            row["boxes"] = [
                box for source in paragraph.sources if source.page == page_num
                for box in structure.line_boxes(source.block)
            ]
    else:
        physical = await run_in_threadpool(_read_page, doc, page_num, True)
        rows = await service.rows(page_num, paragraphs, target_lang, physical["text"])
    return {"page": page_num, "rows": rows}


@app.post("/api/document/{doc_id}/position")
async def record_position(doc_id: str, position: ReadingPosition):
    reader = _session(doc_id)["reader"]
    try:
        await run_in_threadpool(reader.visit, position.page, position.paragraph_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"last_page": position.page, "last_paragraph": position.paragraph_id}


@app.post("/api/document/{doc_id}/translate/stream")
async def paragraph_stream(doc_id: str, req: ParagraphRequest):
    service = _session(doc_id)["paragraphs"]
    targets = await _paragraph_target(service, req.target_lang, req.page, req.paragraph_id)

    async def generate():
        async with aclosing(service.stream(targets, req)) as events:
            async for event in events:
                yield json.dumps(event, ensure_ascii=False) + "\n"

    return StreamingResponse(generate(), media_type="application/x-ndjson")


@app.post("/api/document/{doc_id}/jobs/{job_id}/stop")
async def stop_job(doc_id: str, job_id: str):
    service = _session(doc_id)["paragraphs"]
    job = service.jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "کار فعالی با این شناسه پیدا نشد.")
    service.stop(job)
    return {"job_id": job_id}


@app.post("/api/document/{doc_id}/paragraphs/{paragraph_id}/versions")
async def change_version(doc_id: str, paragraph_id: str, req: VersionRequest, request: Request):
    service = _session(doc_id)["paragraphs"]
    p, = await _paragraph_target(service, req.target_lang, pid=paragraph_id)
    with ollama_errors("ویرایش"):
        try:
            return await service.change(p, req, request.is_disconnected)
        except asyncio.CancelledError:
            raise HTTPException(409, "روان‌سازی لغو شد.")
        except ValueError as exc:
            raise HTTPException(409, str(exc))


# ─── Glossary ────────────────────────────────────────────────

def _known_language(language):
    if language not in ollama_service.SUPPORTED_LANGUAGES:
        raise HTTPException(422, "زبان معتبر نیست.")


async def _glossary_change(work, *args):
    """A conflict also carries the term as it is now, so the list can show it."""
    try:
        return asdict(await run_in_threadpool(work, *args))
    except TermConflict as exc:
        return JSONResponse(status_code=409, content={"detail": str(exc), "term": asdict(exc.term)})
    except KeyError:
        raise HTTPException(404, "اصطلاح پیدا نشد.")
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/document/{doc_id}/terms")
async def read_terms(doc_id: str, target_lang: str = "fa"):
    glossary = _session(doc_id)["glossary"]
    _known_language(target_lang)
    try:
        return {"terms": await run_in_threadpool(glossary.read, target_lang)}
    except ValueError as exc:
        raise HTTPException(404, str(exc))


@app.get("/api/document/{doc_id}/terms/mismatches")
async def read_mismatches(doc_id: str, target_lang: str = "fa"):
    glossary = _session(doc_id)["glossary"]
    _known_language(target_lang)
    try:
        return {"mismatches": await run_in_threadpool(glossary.mismatches, target_lang)}
    except ValueError as exc:
        raise HTTPException(404, str(exc))


@app.post("/api/document/{doc_id}/terms")
async def add_term(doc_id: str, req: TermRequest):
    glossary = _session(doc_id)["glossary"]
    _known_language(req.target_lang)
    return await _glossary_change(glossary.add, req.target_lang, req.source, req.target, req.state)


async def _moving(source, pause=.5):
    """One JSON object per line, and a blank line after each quiet `pause` in seconds.

    Kaspersky was seen to hold back a stream that goes silent, so an event reached the
    browser only with the next one. Closing the request also closes the work behind it.
    """
    waiting = None
    async with aclosing(source) as events:
        try:
            while True:
                waiting = waiting or asyncio.ensure_future(anext(events, None))
                await asyncio.wait({waiting}, timeout=pause)
                if not waiting.done():
                    yield "\n"
                    continue
                event, waiting = waiting.result(), None
                if event is None:
                    return
                yield json.dumps(event, ensure_ascii=False) + "\n"
        finally:
            if waiting:
                waiting.cancel()
                await asyncio.gather(waiting, return_exceptions=True)


@app.post("/api/document/{doc_id}/terms/scan")
async def scan_terms(doc_id: str, req: TermScan):
    doc = _session(doc_id)
    _known_language(req.target_lang)
    events = scan_book(doc["paragraph_index"], doc["glossary"], req.target_lang)
    return StreamingResponse(_moving(events), media_type="application/x-ndjson")


@app.post("/api/document/{doc_id}/terms/suggest")
async def suggest(doc_id: str, req: TermSuggest):
    glossary = _session(doc_id)["glossary"]
    _known_language(req.target_lang)
    events = suggest_terms(glossary, req.target_lang, req.model)
    return StreamingResponse(_moving(events), media_type="application/x-ndjson")


@app.post("/api/document/{doc_id}/terms/translate")
async def translate_term(doc_id: str, req: TermTranslate):
    """A suggestion for the term being added. A stream, so that dropping the request stops the model."""
    storage = _session(doc_id)["storage"]
    _known_language(req.target_lang)
    try:
        source = clean_source(req.source)
        subject = await run_in_threadpool(storage.subject)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    events = suggest_term(source, req.text, req.target_lang, req.model, subject)
    return StreamingResponse(_moving(events), media_type="application/x-ndjson")


@app.post("/api/document/{doc_id}/terms/{term_id}")
async def change_term(doc_id: str, term_id: int, req: TermChange):
    glossary = _session(doc_id)["glossary"]
    return await _glossary_change(glossary.change, term_id, req.action, req.revision, req.target)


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
                background=req.background,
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


@app.get("/api/models/loaded")
async def get_loaded_models():
    """مدل‌هایی که همین حالا در حافظه‌اند"""
    with ollama_errors("Loaded models"):
        return {"loaded": await ollama_service.loaded_models()}


@app.post("/api/models/warm")
async def warm_model(req: WarmRequest, request: Request):
    """بارگذاری مدل در حافظه پیش از اولین ترجمه"""
    with ollama_errors("Model load"):
        return {"model": await ollama_service.warm_up(req.model, request.is_disconnected)}


@app.get("/api/health")
async def health():
    """بررسی سلامت سرور"""
    return {"status": "ok"}
