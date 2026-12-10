"""Integration tests for unfurl cards: the public /_og thumb and the og document
served to link-preview crawlers over the public tunnel."""

import re

import pytest

from drop import auth, server, storage, thumbs, unfurl


@pytest.fixture
def client(drop_home):
    server.app.config["TESTING"] = True
    return server.app.test_client()


BASE = "https://mythic-drop.powrd.cc"
_TUNNEL = {"CF-Connecting-IP": "203.0.113.7", "CF-Ray": "abc-DFW"}
TG = "TelegramBot (like TwitterBot)"
CHROME = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _ext(ua):
    return {**_TUNNEL, "User-Agent": ua}


def _write_png(path):
    import pymupdf
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 400, 300))
    pix.clear_with(210)
    pix.save(str(path))


def _img(tmp_path, pid, **kw):
    src = tmp_path / f"{pid}.png"
    _write_png(src)
    storage.add_page(storage.Page(page_id=pid, source=src, type="static", **kw))
    return src


def _html(tmp_path, pid, **kw):
    src = tmp_path / f"{pid}.html"
    src.write_text(f"<h1>{pid}</h1>")
    storage.add_page(storage.Page(page_id=pid, source=src, type="static", **kw))
    return src


def _managed(drop_home):
    (drop_home / "managed_tunnel").write_text(BASE + "\n")


def _meta(body: str, prop: str) -> str | None:
    m = re.search(r'<meta (?:property|name)="%s" content="([^"]*)"' % re.escape(prop), body)
    return m.group(1) if m else None


# ---- /_og/<id>.png (public thumb) ----

def test_og_png_public_page_over_tunnel_no_otp(client, drop_home, tmp_path):
    _img(tmp_path, "og1", is_public=True)
    r = client.get("/_og/og1.png", headers=_TUNNEL)
    assert r.status_code == 200 and r.data[:8] == _PNG_MAGIC
    assert r.mimetype == "image/png"


@pytest.mark.parametrize("hdrs", [_TUNNEL, {}])
def test_og_png_404_for_tailnet_only_page(client, drop_home, tmp_path, hdrs):
    _img(tmp_path, "og2")                                   # state A
    assert client.get("/_og/og2.png", headers=hdrs).status_code == 404


@pytest.mark.parametrize("hdrs", [_TUNNEL, {}])
def test_og_png_404_for_password_page(client, drop_home, tmp_path, hdrs):
    _img(tmp_path, "og3", password_hash=auth.hash_password("pw"))   # state B
    assert client.get("/_og/og3.png", headers=hdrs).status_code == 404


def test_og_png_404_for_missing_and_app(client, drop_home, tmp_path):
    storage.add_page(storage.Page(page_id="ogapp", source=tmp_path, type="app",
                                  is_public=True))
    assert client.get("/_og/nope.png", headers=_TUNNEL).status_code == 404
    assert client.get("/_og/ogapp.png", headers=_TUNNEL).status_code == 404


def test_og_png_404_when_no_thumb_possible(client, drop_home, tmp_path, monkeypatch):
    monkeypatch.setattr(thumbs, "find_browser", lambda: None)
    _html(tmp_path, "og4", is_public=True)
    assert client.get("/_og/og4.png", headers=_TUNNEL).status_code == 404


# ---- og document for crawlers (serve_page) ----

def test_crawler_gets_og_card_on_public_page(client, drop_home, tmp_path):
    _managed(drop_home)
    _img(tmp_path, "c1", is_public=True, name="deck", description="Q4 numbers")
    r = client.get("/p/c1/deck/", headers=_ext(TG))
    assert r.status_code == 200 and r.mimetype == "text/html"
    body = r.get_data(as_text=True)
    assert _meta(body, "og:title") == "deck"
    assert _meta(body, "og:description") == "Q4 numbers"
    assert _meta(body, "og:type") == "website"
    assert _meta(body, "og:site_name") == "drop"
    assert _meta(body, "og:url") == f"{BASE}/p/c1/deck/"
    assert _meta(body, "og:image") == f"{BASE}/_og/c1.png"
    assert _meta(body, "twitter:card") == "summary_large_image"
    assert _meta(body, "twitter:image") == f"{BASE}/_og/c1.png"
    assert "http://" not in body
    assert r.data[:8] != _PNG_MAGIC                       # not the content


def test_og_card_escapes_name_and_description(client, drop_home, tmp_path):
    _managed(drop_home)
    _img(tmp_path, "c2", is_public=True, name='x"<script>',
         description='<b>"hi"</b> & bye')
    body = client.get("/p/c2/", headers=_ext(TG)).get_data(as_text=True)
    assert "<script>" not in body and "<b>" not in body
    assert _meta(body, "og:description") == "&lt;b&gt;&quot;hi&quot;&lt;/b&gt; &amp; bye"


def test_og_card_default_description_and_id_title(client, drop_home, tmp_path):
    _managed(drop_home)
    _img(tmp_path, "c3", is_public=True)
    body = client.get("/p/c3/", headers=_ext(TG)).get_data(as_text=True)
    assert _meta(body, "og:title") == "c3"
    assert _meta(body, "og:description") == "Shared with drop"
    assert _meta(body, "og:url") == f"{BASE}/p/c3/"


def test_human_gets_original_bytes_over_tunnel(client, drop_home, tmp_path):
    _managed(drop_home)
    src = _img(tmp_path, "h1", is_public=True)
    r = client.get("/p/h1/", headers=_ext(CHROME))
    assert r.status_code == 200 and r.data == src.read_bytes()
    html_src = _html(tmp_path, "h2", is_public=True)
    r2 = client.get("/p/h2/", headers=_ext(CHROME))
    assert r2.data == html_src.read_bytes()
    assert b"og:" not in r2.data


def test_crawler_on_tailnet_gets_normal_page(client, drop_home, tmp_path):
    _html(tmp_path, "t1", is_public=True)
    body = client.get("/p/t1/", headers={"User-Agent": TG}).get_data(as_text=True)
    assert "og:title" not in body and "<h1>t1</h1>" in body


def test_crawler_on_password_page_gets_login_no_og(client, drop_home, tmp_path):
    _managed(drop_home)
    _img(tmp_path, "b1", password_hash=auth.hash_password("pw"))
    r = client.get("/p/b1/", headers=_ext(TG))
    assert r.status_code == 401
    assert b"og:" not in r.data


def test_crawler_on_tailnet_only_page_404(client, drop_home, tmp_path):
    _managed(drop_home)
    _img(tmp_path, "a1")
    r = client.get("/p/a1/", headers=_ext(TG))
    assert r.status_code == 404 and b"og:" not in r.data


def test_og_card_without_thumb_omits_image(client, drop_home, tmp_path, monkeypatch):
    monkeypatch.setattr(thumbs, "find_browser", lambda: None)
    _managed(drop_home)
    _html(tmp_path, "n1", is_public=True, name="notes")
    body = client.get("/p/n1/notes/", headers=_ext(TG)).get_data(as_text=True)
    assert _meta(body, "og:title") == "notes"
    assert _meta(body, "og:image") is None
    assert _meta(body, "twitter:image") is None
    assert _meta(body, "twitter:card") == "summary"


def test_og_urls_https_without_managed_tunnel(client, drop_home, tmp_path):
    _img(tmp_path, "f1", is_public=True)
    body = client.get("/p/f1/", headers=_ext(TG)).get_data(as_text=True)
    assert _meta(body, "og:url") == "https://localhost/p/f1/"
    assert _meta(body, "og:image") == "https://localhost/_og/f1.png"


def test_og_urls_forced_https_for_http_base(client, drop_home, tmp_path):
    (drop_home / "managed_tunnel").write_text("http://mythic-drop.powrd.cc\n")
    _img(tmp_path, "f2", is_public=True)
    body = client.get("/p/f2/", headers=_ext(TG)).get_data(as_text=True)
    assert _meta(body, "og:url") == f"{BASE}/p/f2/"


# ---- UA tally ----

def test_tally_records_external_public_requests_only(client, drop_home, tmp_path):
    _img(tmp_path, "u1", is_public=True)
    _img(tmp_path, "u2")                                  # state A
    client.get("/p/u1/", headers=_ext(CHROME))
    client.get("/p/u1/", headers=_ext(TG))
    client.get("/p/u1/", headers=_ext(TG))
    client.get("/p/u1/", headers={"User-Agent": "tailnet-agent"})   # tailnet: not recorded
    client.get("/p/u2/", headers=_ext("state-a-agent"))             # not public: not recorded
    t = unfurl.load_tally()
    assert t[CHROME]["count"] == 1 and t[CHROME]["crawler"] is False
    assert t[TG]["count"] == 2 and t[TG]["crawler"] is True
    assert "tailnet-agent" not in t and "state-a-agent" not in t


def test_crawler_gets_real_subasset_of_folder_page(client, drop_home, tmp_path):
    # A folder page's own og:image / assets (e.g. fetched by slack-imgproxy)
    # must be served as bytes — only the page root becomes the card.
    _managed(drop_home)
    d = tmp_path / "site"
    d.mkdir()
    (d / "index.html").write_text("<h1>site</h1>")
    (d / ".drop-publish").write_text("index.html\nhero.png\n")
    _write_png(d / "hero.png")
    storage.add_page(storage.Page(page_id="fd1", source=d, type="static",
                                  is_public=True, name="site"))
    r = client.get("/p/fd1/site/hero.png", headers=_ext("Slack-ImgProxy (+https://api.slack.com/robots)"))
    assert r.status_code == 200 and r.data[:8] == _PNG_MAGIC
    root = client.get("/p/fd1/site/", headers=_ext(TG)).get_data(as_text=True)
    assert _meta(root, "og:title") == "site"
    assert _meta(client.get("/p/fd1/", headers=_ext(TG)).get_data(as_text=True), "og:title") == "site"


# ---- final-review fixes ----

def test_og_card_not_publicly_cacheable_and_varies_on_ua(client, drop_home, tmp_path):
    _img(tmp_path, "cc1", is_public=True)
    r = client.get("/p/cc1/", headers=_ext(TG))
    assert "public" not in r.headers.get("Cache-Control", "")
    assert "User-Agent" in r.headers.get("Vary", "")
    human = client.get("/p/cc1/", headers=_ext(CHROME))
    assert "User-Agent" in human.headers.get("Vary", "")


def _renderable_html(tmp_path, monkeypatch, pid, result):
    calls = []
    monkeypatch.setattr(thumbs, "can_thumb", lambda page: True)

    def fake_render(page, base):
        calls.append(page.page_id)
        if result:
            thumbs.thumb_path(page.page_id).parent.mkdir(parents=True, exist_ok=True)
            _write_png(thumbs.thumb_path(page.page_id))
            return thumbs.thumb_path(page.page_id)
        return None
    monkeypatch.setattr(thumbs, "render", fake_render)
    _html(tmp_path, pid, is_public=True)
    return calls


def test_og_png_failed_render_not_retried_per_request(client, drop_home, tmp_path, monkeypatch):
    calls = _renderable_html(tmp_path, monkeypatch, "rr1", result=False)
    for _ in range(5):
        assert client.get("/_og/rr1.png", headers=_TUNNEL).status_code == 404
    assert calls == ["rr1"]                      # negative-cached after one failure


def test_og_png_does_not_wait_on_busy_render(client, drop_home, tmp_path, monkeypatch):
    calls = _renderable_html(tmp_path, monkeypatch, "rr2", result=True)
    assert server._og_render_lock.acquire(blocking=False)
    try:
        r = client.get("/_og/rr2.png", headers=_TUNNEL)
    finally:
        server._og_render_lock.release()
    assert r.status_code == 404 and calls == []  # no thread parked behind chromium
    r2 = client.get("/_og/rr2.png", headers=_TUNNEL)
    assert r2.status_code == 200 and calls == ["rr2"]
