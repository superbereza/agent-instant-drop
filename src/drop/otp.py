"""Master TOTP for a drop instance.

One secret per instance lives in ~/.drop/index_otp (mode 0600). It gates the
dashboard over the public tunnel and acts as an owner-bypass on shared pages:
a valid 6-digit code = "I'm the owner". Enrollment yields a 1Password-friendly
`otpauth://` URI plus a QR (SVG for the dashboard, ANSI for the terminal).

All TOTP crypto is delegated to `pyotp`; QR rendering to `segno`. Both are
pure-Python. The owner cookie is a signed, time-stamped token (auth.sign_cookie,
keyed by a per-instance server secret), so it expires server-side, can't be
forged without that key, and is invalidated the moment the TOTP secret changes.
"""

import io
import os
import time
from pathlib import Path

import pyotp
import segno

from . import config
from .auth import sign_cookie, verify_cookie


def _otp_file() -> Path:
    base = Path(os.environ.get("DROP_HOME") or Path.home() / ".drop")
    return base / "index_otp"


def _pending_file() -> Path:
    base = Path(os.environ.get("DROP_HOME") or Path.home() / ".drop")
    return base / "index_otp.pending"


def read_secret() -> str | None:
    """The base32 TOTP secret, or None when OTP is not enrolled."""
    f = _otp_file()
    if not f.exists():
        return None
    try:
        s = f.read_text().strip()
    except OSError:
        return None
    return s or None


def is_enabled() -> bool:
    return read_secret() is not None


def enable() -> str:
    """Enrol (idempotently) and return the secret. Writes mode 0600."""
    existing = read_secret()
    if existing:
        return existing
    secret = pyotp.random_base32()
    f = _otp_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    # Create 0600 atomically (O_EXCL + mode) — never a world-readable window
    # between write and chmod. A racing concurrent enable() loses O_EXCL and
    # falls back to the secret the winner wrote.
    try:
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        cancel_enroll()
        return read_secret() or secret
    try:
        os.write(fd, (secret + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    cancel_enroll()  # an active secret voids any half-finished enrollment
    return secret


def read_pending() -> str | None:
    """The pending (not-yet-confirmed) enrollment secret, or None. A pending
    enrollment older than OTP_PENDING_TTL_SEC is expired — removed and treated
    as absent, so an abandoned QR can't be confirmed days later."""
    f = _pending_file()
    if not f.exists():
        return None
    try:
        if time.time() - f.stat().st_mtime > config.OTP_PENDING_TTL_SEC:
            f.unlink(missing_ok=True)
            return None
        s = f.read_text().strip()
    except OSError:
        return None
    return s or None


def begin_enroll() -> str:
    """Start (or resume) enrollment: write a *pending* secret — shown as a QR to
    scan — that is NOT active until confirm_enroll() verifies a code against it.
    Idempotent: reopening returns the same pending secret, so the QR stays stable."""
    pending = read_pending()
    if pending:
        return pending
    secret = pyotp.random_base32()
    f = _pending_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    # O_EXCL so two concurrent begins don't desync (the loser reuses the winner's
    # pending secret), mirroring enable().
    try:
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return read_pending() or secret
    try:
        os.write(fd, (secret + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    return secret


def confirm_enroll(code: str) -> bool:
    """Verify `code` against the pending secret; on success promote it to the
    active secret (atomic rename) and clear the pending file. Returns success.
    A bad code leaves the pending enrollment in place so the owner can retry."""
    if read_secret() is not None:
        return False  # already enabled — never clobber the active secret
    pending = read_pending()
    if not pending or not verify(code, pending):
        return False
    _otp_file().parent.mkdir(parents=True, exist_ok=True)
    os.replace(_pending_file(), _otp_file())  # atomic; preserves the 0600 mode
    return True


def cancel_enroll() -> None:
    _pending_file().unlink(missing_ok=True)


def disable() -> None:
    _otp_file().unlink(missing_ok=True)
    cancel_enroll()


def verify(code: str, secret: str | None = None) -> bool:
    """True iff `code` is a valid TOTP for the (current) secret. Tolerates
    spaces, rejects empties, and allows ±1 step (±30 s) of clock drift."""
    if secret is None:
        secret = read_secret()
    if not secret:
        return False
    code = (code or "").replace(" ", "").strip()
    if not code:
        return False
    try:
        return pyotp.TOTP(secret).verify(code, valid_window=1)
    except Exception:
        return False  # malformed/tampered secret → not valid, never raise


def provisioning_uri(secret: str, label: str) -> str:
    """`otpauth://totp/...` URI that 1Password / Google Authenticator import
    from a QR or by hand."""
    return pyotp.TOTP(secret).provisioning_uri(name=label, issuer_name="drop")


def cookie_token(secret: str) -> str:
    """The owner-cookie value for a secret: a signed, time-stamped token (not a
    bare hash), so it expires server-side and can't be forged from a leak of the
    stored secret alone."""
    return sign_cookie("otp", secret)


def cookie_ok(cookie_value: str | None, secret: str | None = None) -> bool:
    """True iff a `drop_otp` cookie is a valid, unexpired owner token for the
    current secret. Constant-time; never raises (a non-ASCII/garbage cookie is
    simply invalid, not a 500)."""
    if secret is None:
        secret = read_secret()
    if not secret or not cookie_value:
        return False
    return verify_cookie("otp", secret, cookie_value, config.OTP_COOKIE_TTL_SEC)


def qr_svg(data: str) -> str:
    """Inline <svg> (no XML prolog) for `data`; strokes follow currentColor so
    it adapts to light/dark."""
    buff = io.BytesIO()
    # segno rejects "currentColor" as a colour, so render default black and
    # swap the stroke token — currentColor lets the QR follow the page's text
    # colour (works in both light and dark).
    segno.make(data, error="m").save(
        buff, kind="svg", xmldecl=False, svgns=True, scale=4, border=2)
    return buff.getvalue().decode("utf-8").replace('stroke="#000"', 'stroke="currentColor"')


def qr_ascii(data: str) -> str:
    """Terminal QR (block characters) for `data`, as a string."""
    buff = io.StringIO()
    segno.make(data, error="m").terminal(buff, border=1)
    return buff.getvalue()
