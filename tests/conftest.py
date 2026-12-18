import pytest

from raven.core import db


@pytest.fixture
def conn(tmp_path):
    """A fresh, fully migrated database for each test."""
    conn = db.connect(tmp_path / "test.db")
    db.migrate(conn)
    yield conn
    conn.close()
