import os
from json import JSONDecodeError
from contextlib import contextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.util import CommandError
from sqlalchemy import create_engine, event, URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session


def storage_path(path: Path) -> Path:
    root = os.getenv("TRANSLATE_TEST_ROOT")
    if os.getenv("TRANSLATE_TESTING") and not root:
        raise ValueError("A temporary test root is required")
    if root and not path.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError("Storage outside the temporary directory")
    return path


class StorageError(RuntimeError):
    def __init__(self):
        super().__init__("خطا در پایگاه دادهٔ محلی. فضای دیسک و دسترسی فایل را بررسی کنید.")


class Database:
    """One engine per application. Never carry a session across a model call."""

    def __init__(self, path: Path):
        path = storage_path(path)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            raise StorageError() from None
        self.engine = create_engine(
            URL.create("sqlite", database=str(path)), hide_parameters=True,
            connect_args={"timeout": 3, "check_same_thread": False},
        )

        @event.listens_for(self.engine, "connect")
        def configure(connection, _):
            connection.isolation_level = None
            connection.execute("PRAGMA foreign_keys=ON")
            tables = {row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            if tables and "alembic_version" not in tables:
                connection.close()
                raise StorageError()
            connection.execute("PRAGMA journal_mode=WAL").fetchone()

        @event.listens_for(self.engine, "begin")
        def begin(connection):
            # Acquire the writer slot before reading a revision, even on Python 3.10.
            writer = connection.get_execution_options().get("writer")
            connection.exec_driver_sql("BEGIN IMMEDIATE" if writer else "BEGIN")

    @contextmanager
    def session(self, *, write=False):
        try:
            with self.engine.connect() as conn:
                conn.execution_options(writer=write)
                with Session(conn, expire_on_commit=False) as session, session.begin():
                    yield session
        except (SQLAlchemyError, JSONDecodeError):
            raise StorageError() from None

    def upgrade(self, version="head"):
        cfg = Config()
        cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "migrations").replace("%", "%%"))
        try:
            with self.engine.connect() as conn:
                conn.execution_options(writer=True)
                with conn.begin():
                    cfg.attributes["connection"] = conn
                    command.upgrade(cfg, version)
        except (SQLAlchemyError, CommandError, OSError):
            raise StorageError() from None

    def start(self):
        self.upgrade()
        self.recover()

    def recover(self):
        from sqlalchemy import update
        from .models import Translation
        with self.session(write=True) as session:
            session.execute(update(Translation)
                            .where(Translation.state.in_(["queued", "translating"]))
                            .values(state="stopped", revision=Translation.revision + 1))

    def close(self):
        self.engine.dispose()
