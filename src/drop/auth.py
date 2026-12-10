"""Shared auth utilities for drop.

- generate_password / generate_auth_creds
- hash_password / verify_password (sha256-based, constant-time compare)
- parse_basic_auth (HTTP basic header → (user, password) or None)
- RateLimiter — in-memory per-(ip,page) attempt counter with sliding window
"""

import base64
import binascii
import hashlib
import hmac
import os
import secrets
import threading
import time
from pathlib import Path

from .config import DEFAULT_AUTH_USER


_PASSWORD_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789"


def generate_password(length: int = 6) -> str:
    """Generate a random password from a confusable-char-free alphabet."""
    return "".join(secrets.choice(_PASSWORD_ALPHABET) for _ in range(length))


def generate_auth_creds() -> tuple[str, str]:
    """Return (user, password) for basic auth. User is fixed (DEFAULT_AUTH_USER)."""
    return (DEFAULT_AUTH_USER, generate_password(12))


def hash_password(password: str) -> str:
    """SHA-256 hash with 'sha256:' prefix."""
    return "sha256:" + hashlib.sha256(password.encode("utf-8")).hexdigest()


def verify_password(password: str, password_hash: str) -> bool:
    """Constant-time verify. Empty hash means 'no password required'."""
    if not password_hash:
        return True
    expected = hash_password(password)
    return secrets.compare_digest(expected, password_hash)


def parse_basic_auth(header: str) -> tuple[str, str] | None:
    """Decode an HTTP `Authorization: Basic ...` header.

    Returns (user, password) or None for any malformed input. password may
    contain colons (only the first colon is the separator).
    """
    if not header.startswith("Basic "):
        return None
    try:
        decoded = base64.b64decode(header[6:]).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return None
    user, sep, password = decoded.partition(":")
    if not sep:
        return None
    return (user, password)


class RateLimiter:
    """Per-(ip, key) sliding-window counter.

    In-memory only — resets on process restart. Suitable for drop's small
    scale; not for high-traffic deployments.
    """

    def __init__(self, max_attempts: int = 3, window_sec: int = 60):
        self.max_attempts = max_attempts
        self.window_sec = window_sec
        # {(ip, key): [timestamp, ...]}
        self._attempts: dict[tuple[str, str], list[float]] = {}
        # waitress serves on 8 threads; without a lock the read-modify-write
        # below races and concurrent attempts slip past the cap.
        self._lock = threading.Lock()

    def check_and_record(self, ip: str, key: str) -> bool:
        """Record an attempt and return True if it is within the limit."""
        now = time.time()
        bucket = (ip, key)
        with self._lock:
            # Drop attempts older than window
            attempts = [t for t in self._attempts.get(bucket, [])
                        if now - t <= self.window_sec]
            if len(attempts) >= self.max_attempts:
                self._attempts[bucket] = attempts
                return False
            attempts.append(now)
            self._attempts[bucket] = attempts
            return True


# ---- Signed auth cookies -----------------------------------------------------
# Auth cookies carry an issue time and an HMAC over (purpose, payload, issue
# time) keyed by a per-instance secret in ~/.drop/cookie_key. This gives three
# things the old "cookie == stored hash" scheme lacked:
#   * a SERVER-side expiry (a stolen/guessed cookie dies after its TTL even if
#     the client keeps sending it),
#   * a leak of pages.json / index.hash no longer forges a cookie (the attacker
#     also needs the server key), and
#   * constant-time verification that never raises on a malformed value.

def _read_cookie_key(f: Path) -> bytes | None:
    """A VALID (>= 32 byte) key from `f`, else None. `bytes.fromhex("")` returns
    b"" without raising, so an empty / truncated / whitespace file would
    otherwise yield a known-constant key an attacker could forge cookies
    against — treat anything shorter than 32 bytes as absent."""
    try:
        raw = bytes.fromhex(f.read_text().strip())
    except (OSError, ValueError):
        return None
    return raw if len(raw) >= 32 else None


def _cookie_key() -> bytes:
    """Per-instance HMAC key (32 random bytes, mode 0600). Created on first use.
    Read fresh from $DROP_HOME so tests pointing elsewhere get their own key."""
    base = Path(os.environ.get("DROP_HOME") or Path.home() / ".drop")
    f = base / "cookie_key"
    existing = _read_cookie_key(f)
    if existing is not None:
        return existing
    key = secrets.token_bytes(32)
    f.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        # File exists. If it holds a valid key (another process won the normal
        # create race), use it. If it is empty/short (crash mid-write, or a
        # cold-start race where the winner hasn't written yet), it is NOT usable
        # as a key — overwrite it atomically with a real one. We must NEVER
        # return an empty/short key: that is a known constant and forgeable.
        if _read_cookie_key(f) is None:
            tmp = f.parent / f".cookie_key.{os.getpid()}.tmp"
            try:
                tfd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                try:
                    os.write(tfd, key.hex().encode("ascii"))
                finally:
                    os.close(tfd)
                os.replace(tmp, f)
            except OSError:
                pass
        return _read_cookie_key(f) or key
    try:
        os.write(fd, key.hex().encode("ascii"))
    finally:
        os.close(fd)
    return key


def _cookie_mac(purpose: str, payload: str, ts: int) -> str:
    msg = f"{purpose}:{payload}:{ts}".encode("utf-8")
    return hmac.new(_cookie_key(), msg, hashlib.sha256).hexdigest()


def sign_cookie(purpose: str, payload: str, now: float | None = None) -> str:
    """A signed cookie value `"<issued_at>.<hmac>"` for (purpose, payload)."""
    ts = int(now if now is not None else time.time())
    return f"{ts}.{_cookie_mac(purpose, payload, ts)}"


def verify_cookie(purpose: str, payload: str, token: str | None,
                  ttl_sec: int, now: float | None = None) -> bool:
    """True iff `token` is a valid, unexpired signature for (purpose, payload).
    Never raises — a malformed or non-ASCII value is simply invalid."""
    if not token or "." not in token:
        return False
    ts_str, _, mac = token.partition(".")
    try:
        ts = int(ts_str)
    except ValueError:
        return False
    now = now if now is not None else time.time()
    if now - ts > ttl_sec or ts - now > 60:  # expired, or issued in the future
        return False
    expected = _cookie_mac(purpose, payload, ts)
    try:
        return hmac.compare_digest(mac, expected)
    except (TypeError, ValueError):
        return False
