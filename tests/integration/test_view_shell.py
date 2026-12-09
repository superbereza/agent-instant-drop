"""Non-HTML single-file pages (PDF, image, …) are wrapped in a thin HTML view
shell over the tailnet, so the floating pills (back / share / download) appear
on every page type — not just HTML. The raw bytes stay at ?raw=1 (what the
shell's <iframe>/<img> loads, Range preserved) and at /_download. Over the
public tunnel the file streams as-is (no shell, no pills)."""

import pytest

from drop import storage, server


@pytest.fixture
def client(drop_home):
    server.app.config["TESTING"] = True
    return server.app.test_client()


_TUNNEL_HDR = {"CF-Connecting-IP": "203.0.113.7", "CF-Ray": "abc-DFW"}
_PDF_BYTES = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
_PNG_BYTES = (b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)


def _file_page(tmp_path, pid, fname, data, **kw):
    src = tmp_path / fname
    src.write_bytes(data)
    storage.add_page(storage.Page(page_id=pid, source=src, type="static", **kw))
    return src


# ── PDF: wrapped on the tailnet, raw at ?raw=1 ──────────────────────────────

def test_pdf_tailnet_view_is_wrapped_with_pills(client, drop_home, tmp_path):
    _file_page(tmp_path, "doc", "report.pdf", _PDF_BYTES, name="Report")
    r = client.get("/p/doc/")
    assert r.status_code == 200
    assert r.headers["Content-Type"].startswith("text/html")
    body = r.data.decode()
    assert "<iframe" in body
    assert "?raw=1" in body              # the embed loads the raw bytes
    assert "ds-float" in body            # floating pills injected


def test_pdf_raw_query_streams_native_pdf(client, drop_home, tmp_path):
    _file_page(tmp_path, "doc", "report.pdf", _PDF_BYTES)
    r = client.get("/p/doc/?raw=1")
    assert r.status_code == 200
    assert r.headers["Content-Type"].startswith("application/pdf")
    assert r.data == _PDF_BYTES
    assert b"<iframe" not in r.data


def test_pdf_raw_supports_range(client, drop_home, tmp_path):
    _file_page(tmp_path, "doc", "report.pdf", _PDF_BYTES)
    r = client.get("/p/doc/?raw=1", headers={"Range": "bytes=0-3"})
    assert r.status_code == 206
    assert r.data == _PDF_BYTES[:4]
    assert r.headers.get("Accept-Ranges") == "bytes"


def test_pdf_external_streams_native_no_shell(client, drop_home, tmp_path):
    _file_page(tmp_path, "pub", "report.pdf", _PDF_BYTES, is_public=True)
    r = client.get("/p/pub/", headers=_TUNNEL_HDR)
    assert r.status_code == 200
    assert r.headers["Content-Type"].startswith("application/pdf")
    assert b"<iframe" not in r.data


def test_no_back_bar_pdf_streams_native(client, drop_home, tmp_path):
    _file_page(tmp_path, "nb", "report.pdf", _PDF_BYTES, back_bar=False)
    r = client.get("/p/nb/")
    assert r.headers["Content-Type"].startswith("application/pdf")
    assert b"<iframe" not in r.data


# ── Images: wrapped with <img> ──────────────────────────────────────────────

def test_image_tailnet_view_is_wrapped_with_img(client, drop_home, tmp_path):
    _file_page(tmp_path, "pic", "photo.png", _PNG_BYTES, name="Photo")
    r = client.get("/p/pic/")
    assert r.status_code == 200
    assert r.headers["Content-Type"].startswith("text/html")
    body = r.data.decode()
    assert "<img" in body and "?raw=1" in body
    assert "ds-float" in body


def test_image_raw_streams_bytes(client, drop_home, tmp_path):
    _file_page(tmp_path, "pic", "photo.png", _PNG_BYTES)
    r = client.get("/p/pic/?raw=1")
    assert r.data == _PNG_BYTES
    assert r.headers["Content-Type"].startswith("image/")


# ── HTML stays directly injected (no iframe shell) ──────────────────────────

def test_html_page_injected_directly_not_wrapped(client, drop_home, tmp_path):
    src = tmp_path / "page.html"
    src.write_text("<!doctype html><html><body><h1>hi</h1></body></html>")
    storage.add_page(storage.Page(page_id="h", source=src, type="static"))
    body = client.get("/p/h/").data.decode()
    assert "ds-float" in body            # pills present
    assert "<iframe" not in body         # but not wrapped in a shell
    assert "<h1>hi</h1>" in body         # original markup preserved
