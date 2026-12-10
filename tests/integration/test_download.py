"""Integration tests for GET /_download/<id> (file → attachment, folder → zip)."""

import io
import zipfile

import pytest

from drop import storage, server, auth


@pytest.fixture
def client(drop_home):
    server.app.config["TESTING"] = True
    return server.app.test_client()


_TUNNEL_HDR = {"CF-Connecting-IP": "203.0.113.7", "CF-Ray": "abc-DFW"}


def _file_page(tmp_path, pid, body="<h1>hello</h1>", **kw):
    src = tmp_path / f"{pid}.html"
    src.write_text(body)
    storage.add_page(storage.Page(page_id=pid, source=src, type="static", **kw))


def _folder_page(tmp_path, pid, **kw):
    d = tmp_path / pid
    (d / "assets").mkdir(parents=True)
    (d / "index.html").write_text("<h1>idx</h1>")
    (d / "assets" / "a.css").write_text("body{}")
    (d / ".drop-publish").write_text("index.html\nassets/**\n")
    storage.add_page(storage.Page(page_id=pid, source=d, type="static", **kw))


def _app_page(tmp_path, pid, **kw):
    storage.add_page(storage.Page(
        page_id=pid, source=tmp_path / pid, type="app", run_cmd="sleep 1", **kw))


def test_download_single_file_as_attachment(client, drop_home, tmp_path):
    _file_page(tmp_path, "f1", body="<h1>hello</h1>")
    r = client.get("/_download/f1")
    assert r.status_code == 200
    assert r.headers["Content-Disposition"].startswith("attachment")
    assert b"<h1>hello</h1>" in r.data


def test_download_folder_streams_zip(client, drop_home, tmp_path):
    _folder_page(tmp_path, "fold")
    r = client.get("/_download/fold")
    assert r.status_code == 200
    assert r.headers["Content-Type"] == "application/zip"
    names = set(zipfile.ZipFile(io.BytesIO(r.data)).namelist())
    assert names == {"index.html", "assets/a.css"}


def test_iter_zip_streams_in_chunks_not_one_blob(drop_home, tmp_path):
    # #12: the zip is produced incrementally (a generator), so a big folder
    # never buffers the whole archive in memory. We assert it yields more than
    # one chunk and the concatenation is a valid zip with the published files.
    _folder_page(tmp_path, "big")
    page = storage.get_page_exact("big")
    chunks = list(server._iter_zip(page))
    assert len(chunks) >= 2                      # streamed, not one blob
    blob = b"".join(chunks)
    names = set(zipfile.ZipFile(io.BytesIO(blob)).namelist())
    assert names == {"index.html", "assets/a.css"}


def test_zip_sink_wrapped_as_non_seekable():
    # The sink must not expose tell()/seek() — that is what makes ZipFile emit
    # data descriptors and never seek back, so streaming stays correct.
    sink = server._ZipSink()
    assert not hasattr(sink, "seek")
    assert not hasattr(sink, "tell")


def test_download_folder_cyrillic_name_header_is_latin1_safe(client, drop_home, tmp_path):
    # Werkzeug encodes header values as latin-1 at socket write; a hand-built
    # Content-Disposition with a raw Cyrillic name would 500 on the real server
    # (the test client masks it by storing the str un-encoded).
    _folder_page(tmp_path, "cyr", name="отчёт")
    r = client.get("/_download/cyr")
    assert r.status_code == 200
    cd = r.headers["Content-Disposition"]
    cd.encode("latin-1")               # must not raise
    assert "filename*=" in cd          # RFC 5987 extended name for the non-ascii name


def test_zip_disposition_strips_quotes_from_ascii_fallback(drop_home):
    # #6: a page name with a " must not break the quoted-string fallback
    # (filename="a"b.zip"); the RFC 5987 filename* still carries the exact name.
    cd = server._zip_disposition('a"b.zip')
    cd.encode("latin-1")                          # header-safe
    assert 'filename="ab.zip"' in cd              # quote stripped from fallback
    assert "filename*=" in cd                     # exact name preserved here


def test_zip_disposition_all_nonascii_name_has_fallback(drop_home):
    cd = server._zip_disposition("отчёт.zip")
    assert 'filename="' in cd and "filename*=" in cd


def test_download_app_404(client, drop_home, tmp_path):
    _app_page(tmp_path, "app1")
    assert client.get("/_download/app1").status_code == 404


def test_download_unknown_404(client, drop_home):
    assert client.get("/_download/nope").status_code == 404


def test_download_md_is_raw_source(client, drop_home, tmp_path):
    # View renders; download gives the raw markdown source, not the rendered HTML.
    src = tmp_path / "doc.md"
    src.write_text("# Raw\n\nbody")
    storage.add_page(storage.Page(page_id="mdd", source=src, type="static"))
    r = client.get("/_download/mdd")
    assert r.status_code == 200
    assert r.headers["Content-Disposition"].startswith("attachment")
    assert r.get_data(as_text=True).startswith("# Raw")


def test_download_tailnet_only_404_over_tunnel(client, drop_home, tmp_path):
    _file_page(tmp_path, "t1")                       # no pw, not public → tailnet-only
    assert client.get("/_download/t1", headers=_TUNNEL_HDR).status_code == 404


def test_download_password_page_gated_over_tunnel_only(client, drop_home, tmp_path):
    _file_page(tmp_path, "p1", password_hash=auth.hash_password("pw"), password="pw")
    # Tailnet: served freely, no cookie needed (password guards the tunnel).
    r = client.get("/_download/p1")
    assert r.status_code == 200 and b"hello" in r.data
    # Over the tunnel: 401 without the cookie, 200 with it.
    assert client.get("/_download/p1", headers=_TUNNEL_HDR).status_code == 401
    client.set_cookie("drop_auth_p1", auth.sign_cookie("page", f"p1:{auth.hash_password('pw')}"))
    r = client.get("/_download/p1", headers=_TUNNEL_HDR)
    assert r.status_code == 200 and b"hello" in r.data
