import pyotp
import pytest

from raven.admin import accounts, security
from raven.core import clock
from raven.core.errors import Conflict, NotFound

PASSWORD = "a very long password"
NOW = 1_800_000_000.0


@pytest.fixture
def box():
    return security.SecretBox(security.SecretBox.generate_key())


@pytest.fixture
def admin(conn, box):
    secret = security.new_totp_secret()
    admin, codes = accounts.create_admin(conn, box, "giscard", PASSWORD, secret)
    return admin, secret, codes


def login(conn, box, password=PASSWORD, code=None, *, secret=None, when=NOW):
    code = code if code is not None else pyotp.TOTP(secret).at(when)
    return accounts.verify_login(conn, box, "giscard", password, code, now=when)


def test_create_admin_stores_no_plain_secret(conn, box, admin):
    _, secret, codes = admin
    row = conn.execute("SELECT * FROM admins").fetchone()
    values = " ".join(str(v) for v in tuple(row))
    assert PASSWORD not in values and secret not in values
    stored = {r[0] for r in conn.execute("SELECT code_hash FROM admin_recovery")}
    assert stored == {security.hash_recovery_code(c) for c in codes}


def test_duplicate_or_invalid_username(conn, box, admin):
    with pytest.raises(Conflict):
        accounts.create_admin(conn, box, "giscard", PASSWORD, security.new_totp_secret())
    with pytest.raises(ValueError):
        accounts.create_admin(conn, box, "Bad Name", PASSWORD, security.new_totp_secret())


def test_login_with_totp(conn, box, admin):
    _, secret, _ = admin
    assert login(conn, box, secret=secret).username == "giscard"


def test_wrong_password_or_code(conn, box, admin):
    _, secret, _ = admin
    assert login(conn, box, "wrong password!!", secret=secret) is None
    assert login(conn, box, code="000000") is None
    assert accounts.verify_login(conn, box, "nobody", PASSWORD, "123456") is None


def test_totp_code_works_once(conn, box, admin):
    _, secret, _ = admin
    assert login(conn, box, secret=secret) is not None
    assert login(conn, box, secret=secret) is None
    assert login(conn, box, secret=secret, when=NOW + 30) is not None


def test_recovery_code_works_once(conn, box, admin):
    admin_, _, codes = admin
    assert login(conn, box, code=codes[0].upper()) is not None
    assert login(conn, box, code=codes[0]) is None
    assert accounts.remaining_recovery_codes(conn, admin_.id) == 9


def test_reset_totp(conn, box, admin):
    admin_, old_secret, old_codes = admin
    token = accounts.create_session(conn, admin_.id)
    new_secret = security.new_totp_secret()
    new_codes = accounts.reset_totp(conn, box, "giscard", new_secret)
    assert login(conn, box, secret=old_secret) is None
    assert login(conn, box, code=old_codes[0]) is None
    assert login(conn, box, secret=new_secret) is not None
    assert login(conn, box, code=new_codes[0]) is not None
    assert accounts.session_admin(conn, token) is None


def test_set_password(conn, box, admin):
    admin_, secret, _ = admin
    token = accounts.create_session(conn, admin_.id)
    accounts.set_password(conn, "giscard", "another long password")
    assert login(conn, box, secret=secret) is None
    assert login(conn, box, "another long password", secret=secret) is not None
    assert accounts.session_admin(conn, token) is None
    with pytest.raises(NotFound):
        accounts.set_password(conn, "nobody", "another long password")


def test_sessions(conn, admin):
    admin_, _, _ = admin
    token = accounts.create_session(conn, admin_.id)
    assert accounts.session_admin(conn, token) == admin_
    assert accounts.session_admin(conn, token + "x") is None
    stored = conn.execute("SELECT id_hash FROM admin_sessions").fetchone()[0]
    assert stored == security.hash_token(token) != token
    accounts.delete_session(conn, token)
    assert accounts.session_admin(conn, token) is None


def test_idle_and_expired_sessions(conn, admin):
    admin_, _, _ = admin
    idle = accounts.create_session(conn, admin_.id)
    expired = accounts.create_session(conn, admin_.id)
    conn.execute(
        "UPDATE admin_sessions SET last_seen_at = ? WHERE id_hash = ?",
        (clock.now(-accounts.SESSION_IDLE_TIMEOUT - 1), security.hash_token(idle)),
    )
    conn.execute(
        "UPDATE admin_sessions SET expires_at = ? WHERE id_hash = ?",
        (clock.now(-1), security.hash_token(expired)),
    )
    assert accounts.session_admin(conn, idle) is None
    assert accounts.session_admin(conn, expired) is None
    assert conn.execute("SELECT count(*) FROM admin_sessions").fetchone()[0] == 0
