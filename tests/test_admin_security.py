import pyotp
import pytest

from raven.admin import security


def test_password_hash_roundtrip():
    password_hash = security.hash_password("correct horse battery")
    assert password_hash.startswith("$argon2id$")
    assert security.verify_password(password_hash, "correct horse battery")
    assert not security.verify_password(password_hash, "wrong password!")


def test_unknown_user_never_verifies():
    assert not security.verify_password(None, "anything at all")


def test_short_passwords_are_rejected():
    with pytest.raises(ValueError):
        security.hash_password("short")


def test_secret_box():
    box = security.SecretBox(security.SecretBox.generate_key())
    token = box.encrypt("JBSWY3DPEHPK3PXP")
    assert "JBSWY3DPEHPK3PXP" not in token
    assert box.decrypt(token) == "JBSWY3DPEHPK3PXP"
    other = security.SecretBox(security.SecretBox.generate_key())
    with pytest.raises(ValueError):
        other.decrypt(token)


def test_invalid_secret_key():
    with pytest.raises(ValueError, match="gen-secret"):
        security.SecretBox("not-a-key")


NOW = 1_800_000_000.0


def code_at(secret, when):
    return pyotp.TOTP(secret).at(when)


def test_totp_accepts_current_and_adjacent_steps():
    secret = security.new_totp_secret()
    step = pyotp.TOTP(secret).timecode(NOW)
    for offset in (-30, 0, 30):
        assert security.match_totp(secret, code_at(secret, NOW + offset), last_step=0, now=NOW) == (
            step + offset // 30
        )
    assert security.match_totp(secret, code_at(secret, NOW + 90), last_step=0, now=NOW) is None


def test_totp_code_cannot_be_replayed():
    secret = security.new_totp_secret()
    step = security.match_totp(secret, code_at(secret, NOW), last_step=0, now=NOW)
    assert security.match_totp(secret, code_at(secret, NOW), last_step=step, now=NOW) is None


@pytest.mark.parametrize("code", ["", "12345", "1234567", "abcdef"])
def test_totp_rejects_malformed_codes(code):
    assert security.match_totp(security.new_totp_secret(), code, last_step=0, now=NOW) is None


def test_provisioning_uri():
    secret = security.new_totp_secret()
    assert len(secret) * 5 >= 160  # base32: 5 bits per character
    uri = security.provisioning_uri(secret, "giscard")
    assert uri.startswith("otpauth://totp/Raven:giscard?")
    assert "issuer=Raven" in uri


def test_recovery_codes():
    codes = security.new_recovery_codes()
    assert len(set(codes)) == 10
    assert all(security.looks_like_recovery_code(c) for c in codes)
    code = codes[0]
    variants = [code.upper(), code.replace("-", ""), f" {code} "]
    assert {security.hash_recovery_code(v) for v in variants} == {security.hash_recovery_code(code)}
    assert not security.looks_like_recovery_code("123456")


def test_csrf():
    token = security.new_session_token()
    assert security.check_csrf(token, security.csrf_token(token))
    assert not security.check_csrf(token, security.csrf_token(security.new_session_token()))
    assert not security.check_csrf(token, None)


def test_login_throttle():
    now = [0.0]
    throttle = security.LoginThrottle(max_failures=2, window=60, clock=lambda: now[0])
    throttle.record_failure("ip", "user")
    assert not throttle.blocked("ip")
    throttle.record_failure("ip2", "user")
    assert throttle.blocked("ip3", "user")  # the username is blocked from any IP
    assert not throttle.blocked("ip", "other-user")
    now[0] = 61
    assert not throttle.blocked("user")
