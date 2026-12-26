"""SQLAlchemy implementation of the paragraph repository."""
from dataclasses import asdict, replace
import json
from tempfile import SpooledTemporaryFile
from threading import RLock

from sqlalchemy import and_, func, select, update

from services.translation_repository import Entry, Version, _ALLOWED
from .engine import StorageError
from .models import Page, StoredParagraph, Translation


def _string_rows(value, *, pairs=False):
    """Validate JSON arrays before converting them to immutable domain values."""
    if value is None:
        return None
    if not isinstance(value, list):
        raise StorageError()
    for row in value:
        if (not isinstance(row, list) or (pairs and len(row) != 2)
                or not all(isinstance(item, str) for item in row)):
            raise StorageError()
    return tuple(map(tuple, value))


def _version(data):
    try:
        settings = _string_rows(data["settings"], pairs=True)
        cells = _string_rows(data["cells"])
        if data["text"] is None:
            return None
        return Version(data["text"], data["kind"], data["model"], data["prompt_version"],
                       settings or (), cells)
    except (KeyError, TypeError, ValueError, AttributeError):
        raise StorageError() from None


class SQLiteRepository:
    def __init__(self, storage):
        self.storage = storage
        self._lock = RLock()
        self._undo = {}
        self._spool = SpooledTemporaryFile(max_size=512 * 1024, mode="w+b")
        self._closed = False

    def close(self):
        with self._lock:
            self._closed = True
            self._undo.clear()
            self._spool.close()

    def _entry(self, key, row):
        if row is None:
            return Entry()
        attempt = row.attempt
        if attempt is not None and (
            not isinstance(attempt, dict)
            or not isinstance(attempt.get("options", {}), dict)
            or not isinstance(attempt.get("prompt", ""), str)
            or not isinstance(attempt.get("glossary", {}), dict)
            or not isinstance(attempt.get("subject", ""), str)
            or (attempt.get("model") is not None and not isinstance(attempt["model"], str))
        ):
            raise StorageError()
        current = _version(vars(row))
        previous = None
        with self._lock:
            ref = self._undo.get(key)
            if ref and ref[0] == row.revision:
                try:
                    self._spool.seek(ref[1])
                    previous = _version(json.loads(self._spool.read(ref[2])))
                except OSError:
                    raise StorageError() from None
        return Entry(row.revision, row.state, current, previous, row.partial or "", attempt)

    def read_many(self, keys):
        result = dict.fromkeys(keys, Entry())
        if self._closed or not result:
            return result
        ids = {k.paragraph_id: k for k in result}
        language = next(iter(result)).language
        with self.storage.db.session() as session:
            query = (select(Translation, StoredParagraph.content_hash).join(StoredParagraph)
                     .where(StoredParagraph.structure_id == self.storage.structure_id,
                            Translation.target_language == language,
                            Translation.paragraph_id.in_(ids.keys())))
            for row, digest in session.execute(query):
                key = ids[row.paragraph_id]
                if key.content_hash == digest:
                    result[key] = self._entry(key, row)
        return result

    def read(self, key):
        return self.read_many([key])[key]

    def coverage(self, language, total_pages):
        sid = self.storage.structure_id
        with self.storage.db.session() as session:
            return self.coverage_in(session, sid, language, total_pages)

    @staticmethod
    def coverage_in(session, sid, language, total_pages):
        indexed = session.scalar(select(func.count()).select_from(Page)
                                 .filter_by(structure_id=sid, indexed=True))
        query = (select(func.count(Translation.text), func.count(StoredParagraph.paragraph_id))
                 .select_from(StoredParagraph)
                 .outerjoin(Translation, and_(
                     Translation.paragraph_id == StoredParagraph.paragraph_id,
                     Translation.target_language == language))
                 .where(StoredParagraph.structure_id == sid, StoredParagraph.translatable))
        done, total = session.execute(query).one()
        return done, total, (100 * done / total if indexed == total_pages and total else None)

    def _write(self, key, expected, *, state=None, version=None, undo=False):
        if self._closed:
            raise RuntimeError("Document closed")
        # BEGIN IMMEDIATE serializes read/check/write, including the first insert.
        with self.storage.db.session(write=True) as session:
            p = session.get(StoredParagraph, key.paragraph_id)
            if not p or p.content_hash != key.content_hash or p.structure_id != self.storage.structure_id:
                raise ValueError("بند یا نسخهٔ متن تغییر کرده است.")
            row = session.get(Translation, (key.paragraph_id, key.language))
            old = self._entry(key, row)
            if expected != old.revision:
                raise ValueError("ترجمه تغییر کرده است. صفحه را دوباره بخوانید.")
            if not row:
                row = Translation(paragraph_id=key.paragraph_id, target_language=key.language)
                session.add(row)
            if undo:
                version = old.previous
                if not version:
                    raise ValueError("نسخه‌ای برای بازگرداندن وجود ندارد.")
            if version:
                row.text, row.kind, row.model = version.text, version.kind, version.model
                row.prompt_version, row.settings = version.prompt_version, version.settings
                row.cells = version.cells
                row.partial = row.attempt = None
                row.state = "completed"
            elif state in _ALLOWED[old.state]:
                row.state = state
            else:
                raise ValueError("وضعیت ترجمه تغییر کرده است.")
            row.revision = expected + 1
            previous = None if undo else old.current if version else old.previous
            ref = self._remember(key, previous, old.revision, version is not None)
        with self._lock:
            if not self._closed and self._undo.get(key, (0,))[0] <= expected:
                if ref:
                    self._undo[key] = (expected + 1, *ref)
                else:
                    self._undo.pop(key, None)
        return replace(old, revision=row.revision, state=row.state, previous=previous,
                       current=version or old.current, partial=row.partial or "", attempt=row.attempt)

    def _remember(self, key, previous, revision, changed):
        # Only offsets live in RAM. Publish the offset after a successful commit.
        with self._lock:
            if not previous or self._closed:
                return None
            if not changed:
                ref = self._undo.get(key)
                return ref[1:] if ref and ref[0] == revision else None
            data = json.dumps(asdict(previous), ensure_ascii=False).encode()
            try:
                offset = self._spool.seek(0, 2)
                self._spool.write(data)
                self._spool.flush()
            except OSError:
                raise StorageError() from None
            return offset, len(data)

    def checkpoint(self, key, partial, attempt, expected):
        with self.storage.db.session(write=True) as session:
            active = (update(Translation).filter_by(
                paragraph_id=key.paragraph_id, target_language=key.language,
                revision=expected, state="translating")
                .where(Translation.paragraph_id.in_(select(StoredParagraph.paragraph_id).filter_by(
                    structure_id=self.storage.structure_id, paragraph_id=key.paragraph_id)))
                .values(partial=partial or None, attempt=attempt if partial else None))
            if self._closed or session.execute(active).rowcount != 1:
                raise ValueError("وضعیت ترجمه تغییر کرده است.")

    def save(self, key, version, *, expected):
        return self._write(key, expected, version=version)

    def transition(self, key, state, *, expected):
        return self._write(key, expected, state=state)

    def undo(self, key, *, expected):
        return self._write(key, expected, undo=True)
