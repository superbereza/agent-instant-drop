"""Unfurl (link-preview) support for public drops.

Chat/social apps (Telegram, Slack, Discord, …) fetch a pasted URL with a
crawler User-Agent and build a preview card from the page's Open Graph tags.
`is_crawler` recognises those agents so the server can hand them a tiny og
document instead of the real content (humans still get the real bytes).

`record_ua` keeps a unique-UA tally with request counts in
~/.drop/unfurl_ua.json — a tuning aid so the owner can see which agents hit
public pages and extend CRAWLER_TOKENS. Served under waitress (threads), so
updates take a lock and write atomically (temp file + os.replace).
"""

import json
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

# Case-insensitive substrings of known link-preview / crawler user-agents.
CRAWLER_TOKENS: tuple[str, ...] = (
    "telegrambot", "slackbot", "slack-imgproxy", "discordbot", "twitterbot",
    "facebookexternalhit", "facebot", "whatsapp", "linkedinbot", "pinterest",
    "redditbot", "skypeuripreview", "vkshare", "embedly", "iframely",
    "applebot", "googlebot", "bingbot",
)

MAX_KEYS = 2000   # distinct UAs kept; beyond it new UAs are dropped (existing still counted)
MAX_UA_LEN = 512  # a hostile client must not bloat the file with a huge UA
NO_UA = "(none)"

_lock = threading.Lock()


def is_crawler(ua: str | None) -> bool:
    """True when `ua` looks like a known link-preview crawler."""
    if not ua:
        return False
    low = ua.lower()
    return any(tok in low for tok in CRAWLER_TOKENS)


def tally_path() -> Path:
    base = Path(os.environ.get("DROP_HOME") or Path.home() / ".drop")
    return base / "unfurl_ua.json"


def load_tally() -> dict:
    """The tally dict; missing or corrupt file → {} (never raises)."""
    try:
        data = json.loads(tally_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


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


def record_ua(ua: str | None, matched: bool) -> None:
    """Count one request from `ua`. Never raises (a tally failure must not
    break serving a page)."""
    key = (ua or "").strip()[:MAX_UA_LEN] or NO_UA
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        with _lock:
            data = load_tally()
            entry = data.get(key)
            if entry is None:
                if len(data) >= MAX_KEYS:
                    return
                entry = data[key] = {"count": 0, "crawler": bool(matched),
                                     "first_seen": now, "last_seen": now}
            entry["count"] = int(entry.get("count", 0)) + 1
            entry["crawler"] = bool(matched)
            entry["last_seen"] = now
            _write_atomic(tally_path(), data)
    except Exception:
        pass


def reset_tally() -> None:
    with _lock:
        tally_path().unlink(missing_ok=True)
