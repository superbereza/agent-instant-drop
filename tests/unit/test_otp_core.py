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


def test_begin_enroll_is_pending_not_active(drop_home):
    s = otp.begin_enroll()
    assert s
    assert otp.read_pending() == s
    assert not otp.is_enabled()          # not active until confirmed
    assert otp.read_secret() is None


def test_begin_enroll_idempotent(drop_home):
    assert otp.begin_enroll() == otp.begin_enroll()  # stable QR while pending


def test_confirm_enroll_valid_code_promotes(drop_home):
    s = otp.begin_enroll()
    code = pyotp.TOTP(s).now()
    assert otp.confirm_enroll(code) is True
    assert otp.is_enabled()
    assert otp.read_secret() == s
    assert otp.read_pending() is None     # pending cleared on promote


def test_confirm_enroll_bad_code_leaves_pending_inactive(drop_home):
    s = otp.begin_enroll()
    bad = "000000" if pyotp.TOTP(s).now() != "000000" else "111111"
    assert otp.confirm_enroll(bad) is False
    assert not otp.is_enabled()
    assert otp.read_pending() == s        # still pending, can retry


def test_confirm_enroll_without_pending_is_false(drop_home):
    assert otp.confirm_enroll("123456") is False


def test_cancel_enroll_clears_pending(drop_home):
    otp.begin_enroll()
    otp.cancel_enroll()
    assert otp.read_pending() is None
    assert not otp.is_enabled()


def test_enable_clears_stale_pending(drop_home):
    # The CLI --on path must not leave a pending behind that could later clobber
    # the active secret via a stray confirm.
    otp.begin_enroll()
    assert otp.read_pending() is not None
    otp.enable()
    assert otp.read_pending() is None


def test_confirm_enroll_refuses_when_already_enabled(drop_home):
    # A valid code for a stale pending must NOT clobber an already-active secret.
    active = otp.enable()
    otp._pending_file().write_text(pyotp.random_base32() + "\n")  # stray pending
    code = pyotp.TOTP(otp.read_pending()).now()
    assert otp.confirm_enroll(code) is False
    assert otp.read_secret() == active            # active untouched


def test_confirm_enroll_garbage_pending_is_false(drop_home):
    otp._pending_file().parent.mkdir(parents=True, exist_ok=True)
    otp._pending_file().write_text("not-valid-base32!!!\n")
    assert otp.confirm_enroll("123456") is False  # verify must not raise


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


def test_pending_enroll_expires(drop_home):
    import os
    from drop import config
    s = otp.begin_enroll()
    assert otp.read_pending() == s
    f = otp._pending_file()
    old = time.time() - config.OTP_PENDING_TTL_SEC - 5
    os.utime(f, (old, old))
    assert otp.read_pending() is None            # expired → treated as absent
    assert otp.begin_enroll() != s               # a fresh secret is minted
