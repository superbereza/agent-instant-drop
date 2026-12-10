"""Per-page preview thumbnails for the gallery.

Images and PDFs render with PyMuPDF — no browser. HTML / markdown / folders /
apps need a headless chromium binary (feature-gated via find_browser()); when
none is present those pages have no thumb and the gallery keeps the live iframe.

Every public entry point is failure-tolerant: a broken source, a missing
browser, or a render timeout yields None (or False), never an exception — a bad
render must not 500 a request or crash the gallery.
"""

import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pymupdf

MAX_W = 800  # cap thumbnail width (px)

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
_DOC_EXTS = _IMAGE_EXTS | {".pdf"}

_render_lock = threading.Lock()  # one screenshot at a time (bound memory)
_browser_cache: list = []  # [resolved] — cached find_browser result


def _drop_home() -> Path:
    return Path(os.environ.get("DROP_HOME") or Path.home() / ".drop")


def thumb_path(page_id: str) -> Path:
    return _drop_home() / "thumbs" / f"{page_id}.png"


def find_browser() -> str | None:
    """A chromium binary to screenshot HTML with, or None. Checks DROP_CHROMIUM,
    PATH, then the Playwright download cache. Cached per process."""
    if _browser_cache:
        return _browser_cache[0]
    found = None
    env = os.environ.get("DROP_CHROMIUM")
    if env and Path(env).exists():
        found = env
    if not found:
        for name in ("chromium", "chromium-browser", "chromium-headless-shell",
                     "google-chrome", "google-chrome-stable", "chrome"):
            p = shutil.which(name)
            if p:
                found = p
                break
    if not found:
        # Match both Playwright layouts: full chromium
        # (chromium-N/chrome-linux/chrome) and the headless shell
        # (chromium_headless_shell-N/chrome-headless-shell-linux64/
        # chrome-headless-shell) that drop-install-browser installs. Prefer the
        # drop-owned ~/.drop/ms-playwright (durable: disk-cleanup wipes
        # ~/.cache/ms-playwright) over the Playwright default cache.
        names = ("chrome-headless-shell", "headless_shell", "chrome", "chromium")
        for cache in (_drop_home() / "ms-playwright",
                      Path.home() / ".cache" / "ms-playwright"):
            if not cache.is_dir():
                continue
            hits = sorted(h for h in cache.rglob("*")
                          if h.name in names and h.is_file() and os.access(h, os.X_OK))
            if hits:
                found = str(hits[-1])
                break
    if found:
        # Cache positive hits only: a negative result must be re-checked so a
        # browser installed after the server started is picked up without a
        # restart (a stale cached None would hide HTML thumbnails forever).
        _browser_cache.append(found)
    return found


def _is_doc_file(page) -> bool:
    """True when the page's source is a single image/PDF file PyMuPDF can render
    without a browser."""
    src = page.source
    return (page.type == "static" and src.is_file()
            and src.suffix.lower() in _DOC_EXTS)


def can_thumb(page) -> bool:
    """Whether a thumbnail can be produced for this page right now. Image/PDF
    always; anything else (HTML, markdown, folder, app) only with a browser."""
    if _is_doc_file(page):
        return True
    return find_browser() is not None


def thumbable_for_display(page) -> bool:
    """Whether the gallery should show a static thumb for this page: either one can
    be rendered now, or one is already cached on disk (survives a vanished browser —
    disk-cleanup wipes the Playwright cache, but ~/.drop/thumbs stays)."""
    return can_thumb(page) or thumb_path(page.page_id).exists()


# is_fresh() runs on every /_thumb and /_og hit; for a directory page the mtime
# scan below is a full-tree rglob. Memo the directory result for a short window
# so a burst of gallery/preview hits on a big folder can't turn into one full
# tree-walk per request. A file's single stat() is cheap and not cached.
_DIR_MTIME_TTL = 10.0
_dir_mtime_cache: dict[str, tuple[float, float]] = {}  # src -> (computed_at, mtime)
_dir_mtime_lock = threading.Lock()


def _dir_mtime(src: Path) -> float:
    return max((f.stat().st_mtime for f in src.rglob("*") if f.is_file()),
               default=0.0)


def _source_mtime(page) -> float:
    src = page.source
    try:
        if src.is_file():
            return src.stat().st_mtime
        if src.is_dir():
            key = str(src)
            now = time.monotonic()
            with _dir_mtime_lock:
                hit = _dir_mtime_cache.get(key)
                if hit is not None and now - hit[0] < _DIR_MTIME_TTL:
                    return hit[1]
            mtime = _dir_mtime(src)
            with _dir_mtime_lock:
                _dir_mtime_cache[key] = (now, mtime)
            return mtime
    except OSError:
        return 0.0
    return 0.0


def is_fresh(page) -> bool:
    """A cached thumb exists and is at least as new as the page source."""
    t = thumb_path(page.page_id)
    if not t.exists():
        return False
    try:
        return t.stat().st_mtime >= _source_mtime(page)
    except OSError:
        return False


def _save_doc_thumb(src: Path, out: Path) -> bool:
    """Render page 0 of an image/PDF to a width-capped PNG. Returns success."""
    doc = pymupdf.open(str(src))
    try:
        if doc.page_count < 1:
            return False
        page = doc.load_page(0)
        w = page.rect.width or MAX_W
        zoom = min(MAX_W / w, 2.0)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        pix.save(str(out))
        return out.exists() and out.stat().st_size > 0
    finally:
        doc.close()


def _downscale_png(path: Path) -> None:
    """Re-render a PNG down to <= MAX_W in place (chromium shots are wider)."""
    doc = pymupdf.open(str(path))
    try:
        page = doc.load_page(0)
        w = page.rect.width or MAX_W
        if w <= MAX_W:
            return
        pix = page.get_pixmap(matrix=pymupdf.Matrix(MAX_W / w, MAX_W / w), alpha=False)
        pix.save(str(path))
    finally:
        doc.close()


def _screenshot(url: str, out: Path) -> bool:
    """Headless-chromium screenshot of `url` into `out` (PNG). One at a time,
    with a timeout. Returns success; swallows all failures."""
    browser = find_browser()
    if not browser:
        return False
    cmd = [browser, "--headless=new", "--hide-scrollbars", "--no-sandbox",
           "--disable-gpu", "--window-size=1200,800",
           "--virtual-time-budget=2500", f"--screenshot={out}", url]
    try:
        with _render_lock:
            subprocess.run(cmd, timeout=20, check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if out.exists() and out.stat().st_size > 0:
            _downscale_png(out)
            return True
    except (OSError, subprocess.SubprocessError):
        pass
    return False


def _page_url(base_url: str, page) -> str:
    # `?_render=1` tells the server this load is an internal thumbnail render:
    # it omits the owner back-bar/pills (so they don't appear in the public /_og
    # image — finding #23) and is never treated as an owner/management request.
    base = base_url.rstrip("/")
    return (f"{base}/p/{page.page_id}/{page.name}/?_render=1" if page.name
            else f"{base}/p/{page.page_id}/?_render=1")


def render(page, base_url: str) -> Path | None:
    """Produce (and cache) the thumbnail for `page`; return its path, or None if
    it can't be rendered. Never raises."""
    out = thumb_path(page.page_id)
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        if _is_doc_file(page):
            ok = _save_doc_thumb(page.source, out)
        elif find_browser():
            ok = _screenshot(_page_url(base_url, page), out)
        else:
            ok = False
        if ok and out.exists() and out.stat().st_size > 0:
            return out
        if out.exists():
            out.unlink(missing_ok=True)
        return None
    except Exception:
        out.unlink(missing_ok=True)
        return None
