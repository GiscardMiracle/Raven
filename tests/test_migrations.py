import pytest

from raven.core import db


def tables(conn):
    rows = conn.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")
    return {row["name"] for row in rows}


@pytest.fixture
def conn(tmp_path):
    conn = db.connect(tmp_path / "test.db")
    yield conn
    conn.close()


@pytest.fixture
def fake_migrations(monkeypatch):
    def install(migrations):
        monkeypatch.setattr(db, "_available_migrations", lambda: migrations)

    return install


def test_pragmas(conn):
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_migrations_are_applied_in_order(conn, fake_migrations):
    fake_migrations(
        [
            (1, "001_a.sql", "CREATE TABLE a (x INTEGER) STRICT;"),
            (2, "002_b.sql", "CREATE TABLE b (y INTEGER REFERENCES a(x)) STRICT;"),
        ]
    )
    assert db.migrate(conn) == ["001_a.sql", "002_b.sql"]
    assert db.schema_version(conn) == 2
    assert tables(conn) == {"a", "b"}


def test_migrate_is_idempotent(conn, fake_migrations):
    fake_migrations([(1, "001_a.sql", "CREATE TABLE a (x INTEGER) STRICT;")])
    db.migrate(conn)
    assert db.migrate(conn) == []
    assert db.schema_version(conn) == 1


def test_only_new_migrations_are_applied(conn, fake_migrations):
    first = (1, "001_a.sql", "CREATE TABLE a (x INTEGER) STRICT;")
    fake_migrations([first])
    db.migrate(conn)
    fake_migrations([first, (2, "002_b.sql", "CREATE TABLE b (y INTEGER) STRICT;")])
    assert db.migrate(conn) == ["002_b.sql"]


def test_failed_migration_changes_nothing(conn, fake_migrations):
    fake_migrations([(1, "001_broken.sql", "CREATE TABLE a (x INTEGER) STRICT;\nNOT SQL;")])
    with pytest.raises(RuntimeError, match="001_broken.sql"):
        db.migrate(conn)
    assert db.schema_version(conn) == 0
    assert tables(conn) == set()


def test_shipped_migrations_are_sequential():
    numbers = [number for number, _, _ in db._available_migrations()]
    assert numbers == list(range(1, len(numbers) + 1))
