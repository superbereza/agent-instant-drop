"""The OTP core (src/drop/otp.py): one master TOTP secret per drop instance,
stored 0600 in ~/.drop/index_otp. Enrollment produces a 1Password-friendly
otpauth:// URI + QR; a valid code is the owner cookie. All crypto is pyotp;
QR is segno. No server/Flask here — pure module."""

import time

import pyotp

from drop import otp


def test_enable_generates_and_persists(drop_home):
    s = otp.enable()
    assert s
    assert otp.read_secret() == s
    assert otp.is_enabled()


def test_read_secret_none_when_absent(drop_home):
    assert otp.read_secret() is None
    assert not otp.is_enabled()


def test_enable_idempotent(drop_home):
    assert otp.enable() == otp.enable()


def test_enable_writes_0600(drop_home):
    otp.enable()
    mode = (drop_home / "index_otp").stat().st_mode & 0o777
    assert mode == 0o600


def test_disable_removes(drop_home):
    otp.enable()
    otp.disable()
    assert not otp.is_enabled()
    assert otp.read_secret() is None


def test_disable_when_absent_is_noop(drop_home):
    otp.disable()  # must not raise
    assert not otp.is_enabled()


def test_verify_accepts_current_code(drop_home):
    s = otp.enable()
    assert otp.verify(pyotp.TOTP(s).now())


def test_verify_tolerates_spaces(drop_home):
    s = otp.enable()
    code = pyotp.TOTP(s).now()
    assert otp.verify(f"{code[:3]} {code[3:]}")


def test_verify_rejects_out_of_window(drop_home):
    s = otp.enable()
    bad = pyotp.TOTP(s).at(time.time() - 120)
    assert not otp.verify(bad)


def test_verify_false_when_disabled(drop_home):
    assert not otp.verify("123456")


def test_verify_false_on_empty(drop_home):
    otp.enable()
    assert not otp.verify("")


def test_cookie_roundtrip(drop_home):
    s = otp.enable()
    assert otp.cookie_ok(otp.cookie_token(s))
    assert not otp.cookie_ok("nope")
    assert not otp.cookie_ok(None)


def test_cookie_ok_false_when_disabled(drop_home):
    assert not otp.cookie_ok("anything")


def test_provisioning_uri_is_1password_shaped(drop_home):
    s = otp.enable()
    uri = otp.provisioning_uri(s, "drop (host)")
    assert uri.startswith("otpauth://totp/")
    assert "issuer=drop" in uri
    assert f"secret={s}" in uri


def test_qr_svg_and_ascii(drop_home):
    s = otp.enable()
    uri = otp.provisioning_uri(s, "drop (host)")
    assert "<svg" in otp.qr_svg(uri)
    assert otp.qr_ascii(uri).strip()
