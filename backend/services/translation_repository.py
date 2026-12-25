"""One repository per open document. Updates compare immutable revisions."""
from collections import OrderedDict
from dataclasses import asdict, dataclass, replace
import json
import tempfile
from typing import Protocol

from .paragraphs import Grid, Paragraph


@dataclass(frozen=True)
class TranslationKey:
    paragraph_id: str
    content_hash: str
    language: str

    @classmethod
    def for_paragraph(cls, paragraph: Paragraph, language: str):
        return cls(paragraph.paragraph_id, paragraph.content_hash, language)


@dataclass(frozen=True)
class Version:
    text: str
    kind: str = "raw"
    model: str | None = None
    prompt_version: str | None = None
    settings: tuple[tuple[str, str], ...] = ()
    cells: Grid | None = None

    def __post_init__(self):
        if not self.text.strip() or self.kind not in {"raw", "edited", "refined"}:
            raise ValueError("Invalid translation version")


@dataclass(frozen=True)
class Entry:
    revision: int = 0
    state: str = "pending"
    current: Version | None = None
    previous: Version | None = None
    partial: str = ""
    attempt: dict | None = None


class TranslationRepository(Protocol):
    def read(self, key: TranslationKey) -> Entry: ...
    def save(self, key: TranslationKey, version: Version, *, expected: int) -> Entry: ...
    def transition(self, key: TranslationKey, state: str, *, expected: int) -> Entry: ...
    def undo(self, key: TranslationKey, *, expected: int) -> Entry: ...
    def close(self) -> None: ...


_ALLOWED = {
    "pending": {"queued"},
    "queued": {"translating", "stopped", "failed"},
    "translating": {"stopped", "failed"},
    "stopped": {"queued"},
    "failed": {"queued"},
    "completed": {"queued"},
}


class MemoryRepository:
    """Bounded hot raw versions with a private temporary file per open book."""

    def __init__(self, raw_limit: int = 256):
        if raw_limit < 1:
            raise ValueError("raw_limit must be positive")
        self.raw_limit = raw_limit
        self._entries: dict[TranslationKey, Entry] = {}
        self._raw = OrderedDict()
        self._file = None
        self._offsets: dict[TranslationKey, tuple[int, int]] = {}
        self._revision = 0
        self._closed = False

    def read(self, key: TranslationKey) -> Entry:
        if key in self._raw:
            self._raw.move_to_end(key)
        if key in self._offsets:
            offset, length = self._offsets[key]
            self._file.seek(offset)
            data = json.loads(self._file.read(length))
            for name in ("current", "previous"):
                version = data[name]
                if version:
                    version["settings"] = tuple(map(tuple, version["settings"]))
                    if version["cells"] is not None:
                        version["cells"] = tuple(map(tuple, version["cells"]))
                    data[name] = Version(**version)
            return Entry(**data)
        return self._entries.get(key, Entry())

    def _evict_oldest(self):
        key = next(iter(self._raw))
        payload = json.dumps(asdict(self._entries[key]), ensure_ascii=False).encode("utf-8")
        if self._file is None:
            self._file = tempfile.TemporaryFile(mode="w+b")
        offset = self._file.seek(0, 2)
        self._file.write(payload)
        self._file.flush()
        # Publish the offset only after the entire record has been written.
        self._offsets[key] = (offset, len(payload))
        del self._entries[key], self._raw[key]

    def _checked(self, key, expected):
        if self._closed:
            raise RuntimeError("Document closed")
        entry = self.read(key)
        if entry.revision != expected:
            raise ValueError("Stale translation revision")
        return entry

    def _write(self, key, entry):
        raw = (entry.state not in {"queued", "translating"} and entry.current
               and entry.current.kind == "raw"
               and (not entry.previous or entry.previous.kind == "raw"))
        if raw and key not in self._raw and len(self._raw) >= self.raw_limit:
            self._evict_oldest()
        self._revision += 1
        entry = replace(entry, revision=self._revision)
        self._offsets.pop(key, None)
        self._entries[key] = entry
        self._raw.pop(key, None)
        if raw:
            self._raw[key] = None
        return entry

    def save(self, key: TranslationKey, version: Version, *, expected: int) -> Entry:
        old = self._checked(key, expected)
        return self._write(key, Entry(state="completed", current=version, previous=old.current))

    def transition(self, key: TranslationKey, state: str, *, expected: int) -> Entry:
        old = self._checked(key, expected)
        if state not in _ALLOWED[old.state]:
            raise ValueError(f"Invalid translation transition: {old.state} -> {state}")
        return self._write(key, replace(old, state=state))

    def undo(self, key: TranslationKey, *, expected: int) -> Entry:
        old = self._checked(key, expected)
        if not old.previous:
            raise ValueError("No previous translation")
        return self._write(key, Entry(state="completed", current=old.previous))

    def close(self):
        self._closed = True
        self._entries.clear()
        self._raw.clear()
        self._offsets.clear()
        if self._file is not None:
            self._file.close()
            self._file = None
