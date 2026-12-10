"""Unfurl (link-preview) support for public drops.

Chat/social apps (Telegram, Slack, Discord, …) fetch a pasted URL with a
crawler User-Agent and build a preview card from the page's Open Graph tags.
`is_crawler` recognises those agents so the server can hand them a tiny og
document instead of the real content (humans still get the real bytes).

`record_ua` keeps a unique-UA tally with request counts in
~/.drop/unfurl_ua.json — a tuning aid so the owner can see which agents hit
public pages and extend CRAWLER_TOKENS. Served under waitress (threads), so
updates take a lock; counts are kept in memory and flushed to disk at most
once per FLUSH_INTERVAL, atomically (temp file + os.replace).
"""

import atexit
import json
import os
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

# Case-insensitive substrings of known link-preview / crawler user-agents.
# Pinterest is matched by its bot forms only ("Pinterestbot", "Pinterest/0.x"):
# its in-app browser sends "[Pinterest/iOS]" — a human who must get the content.
CRAWLER_TOKENS: tuple[str, ...] = (
    "telegrambot", "slackbot", "slack-imgproxy", "discordbot", "twitterbot",
    "facebookexternalhit", "facebot", "whatsapp", "linkedinbot",
    "pinterestbot", "pinterest/0.",
    "redditbot", "skypeuripreview", "vkshare", "embedly", "iframely",
    "applebot", "googlebot", "bingbot",
)

MAX_KEYS = 2000        # distinct UAs kept; beyond it new non-crawler UAs are dropped
CRAWLER_RESERVE = 200  # extra room so junk UAs can't crowd out new crawler UAs
MAX_UA_LEN = 512       # a hostile client must not bloat the file with a huge UA
FLUSH_INTERVAL = 5.0   # seconds; disk writes are debounced off the request path
NO_UA = "(none)"

_lock = threading.Lock()
# Counts not yet on disk, keyed by tally path (DROP_HOME can differ per test /
# invocation). The file is only re-read and rewritten on flush, so a request
# costs a dict update, not a full-file rewrite. Merging deltas into whatever
# is on disk at flush time also means `drop unfurl --reset` (another process)
# is not undone — only counts newer than the last flush land in the new file.
_pending: dict[str, dict] = {}
_last_flush = 0.0


def is_crawler(ua: str | None) -> bool:
    """True when `ua` looks like a known link-preview crawler."""
    if not ua:
        return False
    low = ua.lower()
    return any(tok in low for tok in CRAWLER_TOKENS)


def tally_path() -> Path:
    base = Path(os.environ.get("DROP_HOME") or Path.home() / ".drop")
    return base / "unfurl_ua.json"


def _read_file(path: Path) -> dict:
    """On-disk tally; missing/corrupt → {}, malformed entries dropped."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items()
            if isinstance(k, str) and isinstance(v, dict)}


def _room_for(data: dict, crawler: bool) -> bool:
    limit = MAX_KEYS + (CRAWLER_RESERVE if crawler else 0)
    return len(data) < limit


def _merge(base: dict, deltas: dict) -> dict:
    """`base` with `deltas` added (counts summed), honouring the key cap."""
    out = {k: dict(v) for k, v in base.items()}
    for ua, d in deltas.items():
        e = out.get(ua)
        if e is None:
            if not _room_for(out, d["crawler"]):
                continue
            out[ua] = dict(d)
            continue
        try:
            e["count"] = int(e.get("count", 0)) + d["count"]
        except (TypeError, ValueError):
            e["count"] = d["count"]
        e["crawler"] = d["crawler"]
        e["last_seen"] = d["last_seen"]
        e.setdefault("first_seen", d["first_seen"])
    return out


def load_tally() -> dict:
    """The tally (disk + this process's unflushed counts). Never raises."""
    path = tally_path()
    with _lock:
        return _merge(_read_file(path), _pending.get(str(path), {}))


def _write_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".unfurl_ua.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _flush_locked() -> None:
    global _last_flush
    _last_flush = time.monotonic()
    for key in list(_pending):
        deltas = _pending.pop(key)
        if deltas:
            path = Path(key)
            _write_atomic(path, _merge(_read_file(path), deltas))


def flush() -> None:
    """Write unflushed counts to disk now. Never raises."""
    try:
        with _lock:
            _flush_locked()
    except Exception:
        pass


def record_ua(ua: str | None, matched: bool) -> None:
    """Count one request from `ua`. Cheap (in-memory) on the request path;
    the file is rewritten at most once per FLUSH_INTERVAL. Never raises (a
    tally failure must not break serving a page)."""
    key = (ua or "").strip()[:MAX_UA_LEN] or NO_UA
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        with _lock:
            pend = _pending.setdefault(str(tally_path()), {})
            d = pend.get(key)
            if d is None:
                if not _room_for(pend, matched):  # bound memory between flushes
                    return
                d = pend[key] = {"count": 0, "crawler": bool(matched),
                                 "first_seen": now, "last_seen": now}
            d["count"] += 1
            d["crawler"] = bool(matched)
            d["last_seen"] = now
            if time.monotonic() - _last_flush >= FLUSH_INTERVAL:
                _flush_locked()
    except Exception:
        pass


def reset_tally() -> None:
    path = tally_path()
    with _lock:
        _pending.pop(str(path), None)
        path.unlink(missing_ok=True)


atexit.register(flush)
