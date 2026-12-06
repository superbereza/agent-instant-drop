"""Integration tests for PDF pages.

A `.pdf` page views (on the tailnet) as a themed wrapper that embeds the PDF
and carries the '← drop' bar with the Download affordance; the embed and
external / no-bar requests get the raw PDF bytes; /_download serves it as an
attachment.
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


def test_pdf_view_renders_wrapper_with_bar_and_download(client, drop_home, tmp_path):
    _pdf_page(tmp_path, "doc", name="Report")
    r = client.get("/p/doc/")
    assert r.status_code == 200
    assert r.headers["Content-Type"].startswith("text/html")
    body = r.get_data(as_text=True)
    assert "<iframe" in body and "?raw=1" in body
    assert "← drop" in body                 # back bar injected
    assert "ds-download" in body            # Download affordance present
    assert "/_download/doc" in body         # …wired to the download route


def test_pdf_raw_serves_pdf_bytes_inline(client, drop_home, tmp_path):
    _pdf_page(tmp_path, "doc")
    r = client.get("/p/doc/?raw=1")
    assert r.status_code == 200
    assert r.headers["Content-Type"].startswith("application/pdf")
    assert r.data == _PDF_BYTES
    assert "attachment" not in r.headers.get("Content-Disposition", "")


def test_pdf_external_shared_serves_raw_native(client, drop_home, tmp_path):
    # A shared-out (public) PDF over the tunnel is served raw (native viewer),
    # not wrapped — the wrapper's only value is the bar, which is suppressed
    # externally anyway.
    _pdf_page(tmp_path, "pub", is_public=True)
    r = client.get("/p/pub/", headers=_TUNNEL_HDR)
    assert r.status_code == 200
    assert r.headers["Content-Type"].startswith("application/pdf")
    assert b"<iframe" not in r.data


def test_pdf_no_back_bar_serves_raw(client, drop_home, tmp_path):
    # back_bar off → no chrome to add, so the wrapper is pointless; serve raw.
    _pdf_page(tmp_path, "nb", back_bar=False)
    r = client.get("/p/nb/")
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


def test_pdf_raw_requires_auth_cookie(client, drop_home, tmp_path):
    # Guard the one property that, if broken, leaks private bytes: ?raw=1 on a
    # password-protected PDF with no cookie must 401, not serve the raw bytes.
    # (Pins the auth-before-raw ordering against a future refactor.)
    _pdf_page(tmp_path, "sec", password_hash=auth.hash_password("pw"), password="pw")
    r = client.get("/p/sec/?raw=1")
    assert r.status_code == 401
    assert b"%PDF" not in r.data
    client.set_cookie("drop_auth_sec", auth.hash_password("pw"))
    ok = client.get("/p/sec/?raw=1")
    assert ok.status_code == 200
    assert ok.headers["Content-Type"].startswith("application/pdf")
    assert ok.data == _PDF_BYTES


def test_pdf_raw_resolves_on_slug_url(client, drop_home, tmp_path):
    # The fragile bit: the iframe's relative ?raw=1 must resolve under the slug
    # URL /p/<id>/<name>/ too, not just the bare /p/<id>/ form.
    _pdf_page(tmp_path, "slug", name="My Report")
    r = client.get("/p/slug/My Report/?raw=1")
    assert r.status_code == 200
    assert r.headers["Content-Type"].startswith("application/pdf")
    assert r.data == _PDF_BYTES
