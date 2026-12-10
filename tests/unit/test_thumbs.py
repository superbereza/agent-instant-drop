"""thumbs.py — per-page preview thumbnails. Images/PDFs render via PyMuPDF with
no browser; HTML/decks/apps need a chromium binary (feature-gated). A failed or
unsupported render returns None (the gallery falls back to the live iframe), and
never raises."""

import os
import time

import pymupdf as fitz

from drop import thumbs, storage

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _img(tmp_path, name="a.png"):
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 400, 300))
    pix.clear_with(200)
    p = tmp_path / name
    pix.save(str(p))
    return p


def _pdf(tmp_path, name="a.pdf"):
    doc = fitz.open()
    doc.new_page(width=612, height=792)
    p = tmp_path / name
    doc.save(str(p))
    doc.close()
    return p


def _page(pid, source, type="static"):
    return storage.Page(page_id=pid, source=source, type=type)


def test_render_image_without_browser(drop_home, tmp_path, monkeypatch):
    monkeypatch.setattr(thumbs, "find_browser", lambda: None)
    out = thumbs.render(_page("img1", _img(tmp_path)), "http://127.0.0.1:0")
    assert out and out.exists() and out.read_bytes()[:8] == _PNG_MAGIC


def test_render_pdf_without_browser(drop_home, tmp_path, monkeypatch):
    monkeypatch.setattr(thumbs, "find_browser", lambda: None)
    out = thumbs.render(_page("pdf1", _pdf(tmp_path)), "http://127.0.0.1:0")
    assert out and out.exists() and out.read_bytes()[:8] == _PNG_MAGIC


def test_render_caps_width(drop_home, tmp_path, monkeypatch):
    monkeypatch.setattr(thumbs, "find_browser", lambda: None)
    out = thumbs.render(_page("imgw", _img(tmp_path)), "http://127.0.0.1:0")
    assert fitz.open(str(out))[0].rect.width <= thumbs.MAX_W + 1


def test_render_bad_source_returns_none(drop_home, tmp_path, monkeypatch):
    monkeypatch.setattr(thumbs, "find_browser", lambda: None)
    bad = tmp_path / "x.png"
    bad.write_text("not an image")
    assert thumbs.render(_page("bad", bad), "http://127.0.0.1:0") is None


def test_can_thumb_gating(drop_home, tmp_path, monkeypatch):
    img = _page("i", _img(tmp_path, "i.png"))
    h = tmp_path / "h.html"
    h.write_text("<h1>x</h1>")
    htm = _page("h", h)
    monkeypatch.setattr(thumbs, "find_browser", lambda: None)
    assert thumbs.can_thumb(img) is True
    assert thumbs.can_thumb(htm) is False
    monkeypatch.setattr(thumbs, "find_browser", lambda: "/usr/bin/chromium")
    assert thumbs.can_thumb(htm) is True


def test_can_thumb_app_page_no_browser(drop_home, tmp_path, monkeypatch):
    monkeypatch.setattr(thumbs, "find_browser", lambda: None)
    assert thumbs.can_thumb(_page("app", tmp_path, type="app")) is False


def test_is_fresh_tracks_source_mtime(drop_home, tmp_path, monkeypatch):
    monkeypatch.setattr(thumbs, "find_browser", lambda: None)
    src = _img(tmp_path)
    page = _page("f", src)
    thumbs.render(page, "http://127.0.0.1:0")
    assert thumbs.is_fresh(page) is True
    # Source edited after the thumb → stale.
    future = time.time() + 10
    os.utime(src, (future, future))
    assert thumbs.is_fresh(page) is False


def test_dir_source_mtime_is_memoized(drop_home, tmp_path, monkeypatch):
    # #12: for a directory page, is_fresh()'s full-tree rglob is memoized for a
    # short window, so a burst of hits can't become one tree-walk per request.
    d = tmp_path / "folder"
    (d / "sub").mkdir(parents=True)
    (d / "sub" / "a.txt").write_text("x")
    page = _page("dir1", d)
    calls = []
    real = thumbs._dir_mtime
    monkeypatch.setattr(thumbs, "_dir_mtime", lambda src: calls.append(1) or real(src))
    thumbs._dir_mtime_cache.clear()
    thumbs._source_mtime(page)
    thumbs._source_mtime(page)
    thumbs._source_mtime(page)
    assert len(calls) == 1, "rglob ran per hit instead of once in the TTL window"


def test_dir_source_mtime_recomputes_after_ttl(drop_home, tmp_path, monkeypatch):
    d = tmp_path / "folder2"
    d.mkdir()
    (d / "a.txt").write_text("x")
    page = _page("dir2", d)
    calls = []
    real = thumbs._dir_mtime
    monkeypatch.setattr(thumbs, "_dir_mtime", lambda src: calls.append(1) or real(src))
    thumbs._dir_mtime_cache.clear()
    t = [1000.0]
    monkeypatch.setattr(thumbs.time, "monotonic", lambda: t[0])
    thumbs._source_mtime(page)
    t[0] += thumbs._DIR_MTIME_TTL + 1
    thumbs._source_mtime(page)
    assert len(calls) == 2


def test_thumb_path_under_drop_home(drop_home):
    assert thumbs.thumb_path("abc").parent == drop_home / "thumbs"


def test_find_browser_finds_drop_home_cache(drop_home, tmp_path, monkeypatch):
    # Durable location: disk-cleanup wipes ~/.cache/ms-playwright, so the browser
    # is installed under ~/.drop/ms-playwright (DROP_HOME) — find_browser must look
    # there too, preferring it over ~/.cache.
    thumbs._browser_cache.clear()
    monkeypatch.setattr(thumbs.Path, "home", staticmethod(lambda: tmp_path / "nohome"))
    monkeypatch.setattr(thumbs.shutil, "which", lambda name: None)
    monkeypatch.delenv("DROP_CHROMIUM", raising=False)
    binpath = (drop_home / "ms-playwright" / "chromium_headless_shell-1255"
               / "chrome-headless-shell-linux64" / "chrome-headless-shell")
    binpath.parent.mkdir(parents=True)
    binpath.write_text("#!/bin/sh\n")
    binpath.chmod(0o755)
    assert thumbs.find_browser() == str(binpath)
    thumbs._browser_cache.clear()


def test_find_browser_finds_headless_shell_cache(tmp_path, monkeypatch):
    # drop-install-browser lays the binary out as ms-playwright/
    # chromium_headless_shell-NNNN/chrome-headless-shell-linux64/chrome-headless-shell
    # — a path the old chromium*/chrome-linux*/* glob did not match.
    thumbs._browser_cache.clear()
    monkeypatch.setattr(thumbs.Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(thumbs.shutil, "which", lambda name: None)
    monkeypatch.delenv("DROP_CHROMIUM", raising=False)
    binpath = (tmp_path / ".cache" / "ms-playwright" / "chromium_headless_shell-1255"
               / "chrome-headless-shell-linux64" / "chrome-headless-shell")
    binpath.parent.mkdir(parents=True)
    binpath.write_text("#!/bin/sh\n")
    binpath.chmod(0o755)
    assert thumbs.find_browser() == str(binpath)
    thumbs._browser_cache.clear()


def test_find_browser_finds_full_chromium_cache(tmp_path, monkeypatch):
    # The full chromium package uses chromium-NNNN/chrome-linux/chrome.
    thumbs._browser_cache.clear()
    monkeypatch.setattr(thumbs.Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(thumbs.shutil, "which", lambda name: None)
    monkeypatch.delenv("DROP_CHROMIUM", raising=False)
    binpath = (tmp_path / ".cache" / "ms-playwright" / "chromium-1148"
               / "chrome-linux" / "chrome")
    binpath.parent.mkdir(parents=True)
    binpath.write_text("#!/bin/sh\n")
    binpath.chmod(0o755)
    assert thumbs.find_browser() == str(binpath)
    thumbs._browser_cache.clear()


def test_find_browser_rechecks_after_install(tmp_path, monkeypatch):
    # A negative lookup must NOT be cached: a long-lived server that started
    # before drop-install-browser must pick the browser up without a restart.
    import pathlib
    thumbs._browser_cache.clear()
    monkeypatch.setattr(thumbs.Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(thumbs.shutil, "which", lambda name: None)
    monkeypatch.delenv("DROP_CHROMIUM", raising=False)
    assert thumbs.find_browser() is None
    fake = tmp_path / "chrome"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    monkeypatch.setenv("DROP_CHROMIUM", str(fake))
    assert thumbs.find_browser() == str(fake)
    thumbs._browser_cache.clear()
