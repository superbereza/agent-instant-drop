"""Signed auth cookies (#1 server-side expiry, #13 forge-resistance, #14 safety)."""

import time

from drop import auth


def test_sign_verify_roundtrip(drop_home):
    tok = auth.sign_cookie("page", "pid:hash")
    assert auth.verify_cookie("page", "pid:hash", tok, 900) is True


def test_cookie_expires_server_side(drop_home):
    tok = auth.sign_cookie("otp", "secret", now=1000.0)
    assert auth.verify_cookie("otp", "secret", tok, ttl_sec=100, now=1050.0) is True
    assert auth.verify_cookie("otp", "secret", tok, ttl_sec=100, now=1200.0) is False  # expired


def test_cookie_bound_to_purpose_and_payload(drop_home):
    tok = auth.sign_cookie("page", "pid:hash")
    assert auth.verify_cookie("otp", "pid:hash", tok, 900) is False       # wrong purpose
    assert auth.verify_cookie("page", "pid:other", tok, 900) is False     # wrong payload


def test_cookie_unforgeable_without_server_key(drop_home):
    # Knowing the payload (e.g. a leaked password hash from pages.json) is not
    # enough — without ~/.drop/cookie_key the MAC can't be produced.
    forged = f"{int(time.time())}.{'0' * 64}"
    assert auth.verify_cookie("page", "pid:hash", forged, 900) is False


def test_cookie_non_ascii_is_invalid_not_error(drop_home):
    assert auth.verify_cookie("otp", "secret", "1234.функция", 900) is False
    assert auth.verify_cookie("otp", "secret", "garbage", 900) is False
    assert auth.verify_cookie("otp", "secret", None, 900) is False


def test_cookie_key_is_0600(drop_home):
    auth.sign_cookie("x", "y")
    mode = (drop_home / "cookie_key").stat().st_mode & 0o777
    assert mode == 0o600
