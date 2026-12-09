"""Master TOTP for a drop instance.

One secret per instance lives in ~/.drop/index_otp (mode 0600). It gates the
dashboard over the public tunnel and acts as an owner-bypass on shared pages:
a valid 6-digit code = "I'm the owner". Enrollment yields a 1Password-friendly
`otpauth://` URI plus a QR (SVG for the dashboard, ANSI for the terminal).

All TOTP crypto is delegated to `pyotp`; QR rendering to `segno`. Both are
pure-Python. The owner cookie value is sha256(secret) (via auth.hash_password),
so it cannot be forged without the secret and is invalidated the moment the
secret changes or is removed.
"""

import io
import os
import secrets as _secrets
from pathlib import Path

import pyotp
import segno

from .auth import hash_password


def _otp_file() -> Path:
    base = Path(os.environ.get("DROP_HOME") or Path.home() / ".drop")
    return base / "index_otp"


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
        return read_secret() or secret
    try:
        os.write(fd, (secret + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    return secret


def disable() -> None:
    _otp_file().unlink(missing_ok=True)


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
    return pyotp.TOTP(secret).verify(code, valid_window=1)


def provisioning_uri(secret: str, label: str) -> str:
    """`otpauth://totp/...` URI that 1Password / Google Authenticator import
    from a QR or by hand."""
    return pyotp.TOTP(secret).provisioning_uri(name=label, issuer_name="drop")


def cookie_token(secret: str) -> str:
    """The owner-cookie value for a secret (sha256, not reversible)."""
    return hash_password(secret)


def cookie_ok(cookie_value: str | None, secret: str | None = None) -> bool:
    """Constant-time check that a `drop_otp` cookie matches the current secret."""
    if secret is None:
        secret = read_secret()
    if not secret or not cookie_value:
        return False
    return _secrets.compare_digest(cookie_value, cookie_token(secret))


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
