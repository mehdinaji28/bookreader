import pytest
import main


def test_isolated_storage_before_startup(tmp_path, tmp_upload_dir):
    from db.engine import storage_path
    assert storage_path(main.DB_PATH) == tmp_path / "memory.sqlite3"
    assert tmp_upload_dir.parent == tmp_path
    with pytest.raises(ValueError):
        storage_path(tmp_path.parent / "outside.sqlite3")
    assert not main.DB_PATH.exists()


def test_sqlalchemy_session_rollback(tmp_path):
    from db.engine import Database
    from sqlalchemy import text
    db = Database(tmp_path / "test.sqlite3")
    with db.session(write=True) as session:
        session.execute(text("create table sample(value int)"))
    with pytest.raises(RuntimeError):
        with db.session(write=True) as session:
            session.execute(text("insert into sample values(1)"))
            raise RuntimeError()
    with db.session() as session:
        assert session.scalar(text("PRAGMA journal_mode")) == "wal"
        assert session.scalar(text("PRAGMA foreign_keys")) == 1
        assert session.scalar(text("select count(*) from sample")) == 0
    db.close()


def test_alembic_initial_schema(tmp_path):
    from db.engine import Database, StorageError
    from sqlalchemy import text
    db = Database(tmp_path / "new.sqlite3")
    db.upgrade("0001")
    db.upgrade("0001")
    # Not through the model: it already has the columns of later versions.
    add = text("insert into books(fingerprint,name,format) values('abc','A','pdf')")
    with db.session(write=True) as session:
        session.execute(add)
    with pytest.raises(StorageError):
        with db.session(write=True) as session:
            session.execute(add)
    db.close()


def test_upgrade_preserves_books_and_rejects_unknown_revision(tmp_path):
    from db.engine import Database, StorageError
    from sqlalchemy import text
    db = Database(tmp_path / "upgrade.sqlite3")
    db.upgrade("0001")
    with db.session(write=True) as session:
        session.execute(text("insert into books(fingerprint,name,format) values('abc','A','pdf')"))
    db.upgrade()
    with db.session(write=True) as session:
        assert session.scalar(text("select name from books")) == "A"
        assert session.scalar(text("select count(*) from pages")) == 0
        session.execute(text("update alembic_version set version_num='future'"))
    with pytest.raises(StorageError):
        db.upgrade()
    with db.session() as session:
        assert session.scalar(text("select version_num from alembic_version")) == "future"
    db.close()


def test_schema_matches_models_and_failed_migration_rolls_back(tmp_path, monkeypatch):
    from alembic import command
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from db.engine import Database, StorageError
    from db.models import Base
    from sqlalchemy import inspect

    db = Database(tmp_path / "ddl.sqlite3")
    db.upgrade("0001")
    original = command.upgrade

    def broken(cfg, version):
        original(cfg, version)
        cfg.attributes["connection"].exec_driver_sql("insert into nonexistent values (1)")

    with monkeypatch.context() as patch:
        patch.setattr(command, "upgrade", broken)
        with pytest.raises(StorageError):
            db.upgrade()
    assert "pages" not in inspect(db.engine).get_table_names()
    db.start()
    with db.engine.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), Base.metadata) == []
    db.close()


def test_writer_lock_is_bounded_and_reads_still_work(tmp_path):
    from sqlalchemy import text
    from db.engine import Database, StorageError
    db = Database(tmp_path / "lock.sqlite3")
    db.start()
    with db.session(write=True) as writer:
        writer.execute(text("insert into books(fingerprint,name,format) values('abc','hidden','pdf')"))
        with db.session() as reader:
            assert reader.scalar(text("select count(*) from books")) == 0
            assert reader.scalar(text("PRAGMA busy_timeout")) == 3000
        with pytest.raises(StorageError):
            with db.session(write=True) as other:
                other.execute(text("delete from books"))
    with db.session() as session:
        assert session.scalar(text("select count(*) from books")) == 1
    db.close()


def test_unknown_sqlite_file_is_not_initialized(tmp_path):
    import sqlite3
    from db.engine import Database, StorageError
    path = tmp_path / "unrelated.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.execute("create table something_else(id integer)")
    conn.close()
    db = Database(path)
    with pytest.raises(StorageError):
        db.start()
    db.close()
    with sqlite3.connect(path) as conn:
        assert conn.execute("select name from sqlite_master where type='table'").fetchall() == [("something_else",)]
    conn.close()
