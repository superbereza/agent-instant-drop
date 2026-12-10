"""Integration tests for PDF pages.

On the tailnet a `.pdf` view is wrapped in a thin HTML shell (an <iframe> to the
native viewer) so the floating pills — back / share / download — appear on PDFs
too, not just HTML. The <iframe> loads the raw bytes from `?raw=1`, which streams
the file inline and Range-capable (so the native viewer stays fast). Over the
public tunnel the file streams as-is (no shell). `/_download/<id>` serves it as
an attachment. Full wrap/raw coverage lives in test_view_shell.py; here we pin
the raw stream's native-ness, Range, external path and download.
"""

import pytest

from drop import storage, server, auth


@pytest.fixture
def client(drop_home):
    server.app.config["TESTING"] = True
    return server.app.test_client()


_TUNNEL_HDR = {"CF-Connecting-IP": "203.0.113.7", "CF-Ray": "abc-DFW"}

# A minimal PDF: only the %PDF header matters for these byte-identity assertions.
_PDF_BYTES = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def _pdf_page(tmp_path, pid, **kw):
    src = tmp_path / f"{pid}.pdf"
    src.write_bytes(_PDF_BYTES)
    storage.add_page(storage.Page(page_id=pid, source=src, type="static", **kw))
    return src


def test_pdf_raw_serves_native_inline(client, drop_home, tmp_path):
    # The shell's <iframe> loads ?raw=1 — that streams the file to the native
    # viewer (not an attachment, not an HTML wrapper).
    _pdf_page(tmp_path, "doc", name="Report")
    r = client.get("/p/doc/?raw=1")
    assert r.status_code == 200
    assert r.headers["Content-Type"].startswith("application/pdf")
    assert r.data == _PDF_BYTES
    assert b"<iframe" not in r.data
    assert "attachment" not in r.headers.get("Content-Disposition", "")


def test_pdf_raw_supports_range(client, drop_home, tmp_path):
    # The native viewer fetches the file in byte ranges (what makes it fast);
    # the raw stream must honour Range (send_file does) — a 206 with the slice.
    _pdf_page(tmp_path, "doc")
    r = client.get("/p/doc/?raw=1", headers={"Range": "bytes=0-3"})
    assert r.status_code == 206
    assert r.data == _PDF_BYTES[:4]
    assert r.headers.get("Accept-Ranges") == "bytes"


def test_pdf_external_shared_serves_native(client, drop_home, tmp_path):
    _pdf_page(tmp_path, "pub", is_public=True)
    r = client.get("/p/pub/", headers=_TUNNEL_HDR)
    assert r.status_code == 200
    assert r.headers["Content-Type"].startswith("application/pdf")
    assert b"<iframe" not in r.data


def test_pdf_download_is_attachment(client, drop_home, tmp_path):
    _pdf_page(tmp_path, "doc")
    r = client.get("/_download/doc")
    assert r.status_code == 200
    assert r.headers["Content-Disposition"].startswith("attachment")
    assert r.data == _PDF_BYTES


def test_pdf_tailnet_only_view_404_over_tunnel(client, drop_home, tmp_path):
    # No password, not public → tailnet-only: an external view is a plain 404.
    _pdf_page(tmp_path, "priv")
    assert client.get("/p/priv/", headers=_TUNNEL_HDR).status_code == 404


def test_pdf_view_requires_auth_cookie_over_tunnel(client, drop_home, tmp_path):
    # A password PDF guards the public tunnel: over the tunnel with no cookie it
    # must 401, not leak the bytes; on the tailnet it opens freely.
    _pdf_page(tmp_path, "sec", password_hash=auth.hash_password("pw"), password="pw")
    r = client.get("/p/sec/", headers=_TUNNEL_HDR)
    assert r.status_code == 401
    assert b"%PDF" not in r.data
    # Tailnet: served freely, no cookie. The view is the wrapped shell; the raw
    # bytes come from ?raw=1.
    tn = client.get("/p/sec/")
    assert tn.status_code == 200 and tn.headers["Content-Type"].startswith("text/html")
    raw = client.get("/p/sec/?raw=1")
    assert raw.status_code == 200 and raw.data == _PDF_BYTES
    # Over the tunnel with the cookie: served.
    client.set_cookie("drop_auth_sec", auth.sign_cookie("page", f"sec:{auth.hash_password('pw')}"))
    ok = client.get("/p/sec/", headers=_TUNNEL_HDR)
    assert ok.status_code == 200
    assert ok.headers["Content-Type"].startswith("application/pdf")
    assert ok.data == _PDF_BYTES
