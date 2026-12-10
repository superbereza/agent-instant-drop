"""Integration tests for drop.server — Flask routes with Flask test client.

No subprocess — uses Flask's test client to exercise routes directly.
"""

import html as html_lib
from pathlib import Path

import pytest

import pyotp

from drop import storage, server, auth, config, otp


@pytest.fixture
def client(drop_home):
    server.app.config["TESTING"] = True
    return server.app.test_client()


# Index page

def test_index_lists_no_pages_when_empty(client):
    r = client.get("/")
    assert r.status_code == 200
    # No <a> link to a page
    assert b"<a href=\"/p/" not in r.data


def test_xff_spoof_does_not_bypass_rate_limit(client, drop_home, tmp_path):
    # Regression: the rate limiter must key on the real TCP peer, never on the
    # client-controlled X-Forwarded-For header (which used to reset the bucket).
    server._ip_limiter._attempts.clear()
    server._global_limiter._attempts.clear()
    src = tmp_path / "s.html"
    src.write_text("secret")
    storage.add_page(storage.Page(
        page_id="rlpage", source=src, type="static",
        password_hash=auth.hash_password("pw"),
    ))
    codes = []
    for i in range(8):
        r = client.post("/p/rlpage/", data={"password": "wrong"},
                        headers={"X-Forwarded-For": f"10.0.0.{i}"})
        codes.append(r.status_code)
    # Rotating XFF must not grant unlimited tries — the cap still triggers 429.
    assert 429 in codes


def _enable_index(drop_home, password="idxpw") -> str:
    """Configure the dashboard password and return the auth cookie value."""
    h = auth.hash_password(password)
    (Path(drop_home) / "index.hash").write_text(h)
    return h


def test_index_enumerates_on_tailnet_without_password(client, drop_home, tmp_path):
    src = tmp_path / "report.html"
    src.write_text("<h1>x</h1>")
    storage.add_page(storage.Page(
        page_id="abc123longid", source=src, type="static",
        name="my-report", is_public=True,
    ))
    # No index password, tailnet request (no CF-* headers) → enumerates freely.
    r = client.get("/")
    assert r.status_code == 200
    assert b"<a href=\"/p/abc123longid/" in r.data
    assert b"my-report" in r.data


def test_dashboard_404_over_tunnel(client, drop_home, tmp_path):
    src = tmp_path / "report.html"
    src.write_text("<h1>x</h1>")
    storage.add_page(storage.Page(
        page_id="tunnelidx", source=src, type="static",
        name="my-report", is_public=True,
    ))
    # Over the public tunnel the dashboard is never exposed — plain 404,
    # regardless of whether an index password is set.
    r = client.get("/", headers=_TUNNEL_HDR)
    assert r.status_code == 404
    _enable_index(drop_home)
    r2 = client.get("/", headers=_TUNNEL_HDR)
    assert r2.status_code == 404


def test_index_requires_password_when_set(client, drop_home, tmp_path):
    _enable_index(drop_home)
    r = client.get("/")
    assert r.status_code == 401
    assert r.headers.get("Cache-Control") == "no-store"


def test_index_shows_name_not_page_id(client, drop_home, tmp_path):
    src = tmp_path / "report.html"
    src.write_text("<h1>x</h1>")
    storage.add_page(storage.Page(
        page_id="abc123longid",
        source=src,
        type="static",
        name="my-report",
        is_public=True,
    ))
    cookie = _enable_index(drop_home)
    client.set_cookie("drop_index_auth", auth.sign_cookie("index", cookie))
    r = client.get("/")
    assert r.status_code == 200
    body = r.data.decode()
    # Link shows the slug, not the secret id
    assert ">my-report<" in body
    # But the URL still includes the secret
    assert "/p/abc123longid/" in body


def test_index_escapes_user_content(client, drop_home, tmp_path):
    src = tmp_path / "x.html"
    src.write_text("ok")
    storage.add_page(storage.Page(
        page_id="evilpage",
        source=src,
        type="static",
        name="<script>alert('xss')</script>",
        description="desc <img src=x onerror=alert(1)>",
        is_public=True,
    ))
    cookie = _enable_index(drop_home)
    client.set_cookie("drop_index_auth", auth.sign_cookie("index", cookie))
    r = client.get("/")
    body = r.data.decode()
    # No raw <script>
    assert "<script>alert" not in body
    # The escaped version is present
    assert "&lt;script&gt;" in body or "&amp;lt;script&amp;gt;" in body


# Static page serving

def test_serve_public_static_file(client, drop_home, tmp_path):
    src = tmp_path / "report.html"
    src.write_text("<h1>hello</h1>")
    storage.add_page(storage.Page(
        page_id="pubreport",
        source=src,
        type="static",
        is_public=True,
    ))
    r = client.get("/p/pubreport/")
    assert r.status_code == 200
    assert b"<h1>hello</h1>" in r.data


def test_serve_404_for_unknown_page(client, drop_home):
    r = client.get("/p/nonexistent/")
    assert r.status_code == 404


def test_password_page_served_freely_on_tailnet(client, drop_home, tmp_path):
    # The page password protects the PUBLIC tunnel. On the trusted tailnet the
    # page opens without it — no cookie, no login form, just the content.
    src = tmp_path / "secret.html"
    src.write_text("secret content")
    storage.add_page(storage.Page(
        page_id="secret1",
        source=src,
        type="static",
        password_hash=auth.hash_password("pw"),
    ))
    r = client.get("/p/secret1/")           # tailnet (no CF-* headers), no cookie
    assert r.status_code == 200
    assert b"secret content" in r.data
    assert b"Password required" not in r.data


def test_password_page_prompts_over_tunnel(client, drop_home, tmp_path):
    # Over the public tunnel the same page still demands the password.
    _mk_static(drop_home, tmp_path, "secret1b", password_hash=auth.hash_password("pw"))
    r = client.get("/p/secret1b/", headers=_TUNNEL_HDR)   # no cookie
    assert r.status_code == 401
    assert r.headers.get("Cache-Control") == "no-store"
    assert b"Password required" in r.data


def test_wrong_password_shows_error_message(client, drop_home, tmp_path):
    src = tmp_path / "secret2.html"
    src.write_text("secret content")
    storage.add_page(storage.Page(
        page_id="secret2", source=src, type="static",
        password_hash=auth.hash_password("right"),
    ))
    r = client.post("/p/secret2/", data={"password": "wrong"}, headers=_TUNNEL_HDR)
    assert r.status_code == 401
    # Directional, non-apologetic copy — and HTML-escaped (apostrophe).
    assert b"That password didn" in r.data
    assert b"<script" not in r.data.lower()


def test_login_form_uses_drop_interface_styling(client, drop_home, tmp_path):
    # The form only appears over the tunnel now, so request it that way.
    _mk_static(drop_home, tmp_path, "styled", password_hash=auth.hash_password("pw"))
    body = client.get("/p/styled/", headers=_TUNNEL_HDR).data.decode()
    # drop's own interface vocabulary: system Canvas colors, the .ds-primary
    # blue accent, the drawn key glyph (SVG, not emoji), and the "View" verb.
    assert "CanvasText" in body
    assert "#0a74e6" in body
    assert "\U0001F511" not in body        # no 🔑 emoji — it's a drawn SVG now
    assert '<div class="key"' in body and "<svg" in body
    assert ">View<" in body


def test_default_static_password_is_long():
    # The auto-generated share password errs long (it can face the public
    # internet). Pin the knob + the generator, with no tunnel dependency.
    assert config.STATIC_PASSWORD_LENGTH >= 16
    pw = auth.generate_password(config.STATIC_PASSWORD_LENGTH)
    assert len(pw) == config.STATIC_PASSWORD_LENGTH


def test_serve_with_correct_password_returns_content(client, drop_home, tmp_path):
    src = tmp_path / "secret.html"
    src.write_text("secret content")
    storage.add_page(storage.Page(
        page_id="secret2",
        source=src,
        type="static",
        password_hash=auth.hash_password("right"),
    ))
    r = client.post("/p/secret2/", data={"password": "right"}, follow_redirects=True)
    assert r.status_code == 200
    assert b"secret content" in r.data


def test_serve_with_wrong_password_rejected(client, drop_home, tmp_path):
    src = tmp_path / "secret.html"
    src.write_text("secret content")
    storage.add_page(storage.Page(
        page_id="secret3",
        source=src,
        type="static",
        password_hash=auth.hash_password("right"),
    ))
    r = client.post("/p/secret3/", data={"password": "wrong"})
    assert r.status_code == 401


# Directory + manifest

def test_serve_directory_requires_index_html(client, drop_home, tmp_path):
    src = tmp_path / "site"
    src.mkdir()
    (src / "index.html").write_text("<h1>home</h1>")
    (src / ".drop-publish").write_text("index.html\n")
    storage.add_page(storage.Page(
        page_id="sitepage",
        source=src,
        type="static",
        is_public=True,
    ))
    r = client.get("/p/sitepage/")
    assert r.status_code == 200
    assert b"<h1>home</h1>" in r.data


def test_serve_directory_manifest_blocks_unlisted(client, drop_home, tmp_path):
    src = tmp_path / "site"
    src.mkdir()
    (src / "index.html").write_text("<h1>home</h1>")
    (src / "secret.txt").write_text("nope")
    (src / ".drop-publish").write_text("index.html\n")
    storage.add_page(storage.Page(
        page_id="sitepage2",
        source=src,
        type="static",
        is_public=True,
    ))
    r = client.get("/p/sitepage2/secret.txt")
    assert r.status_code in (403, 404)


def test_serve_blocks_env_file(client, drop_home, tmp_path):
    src = tmp_path / "site"
    src.mkdir()
    (src / "index.html").write_text("ok")
    (src / ".env").write_text("SECRET=x")
    (src / ".drop-publish").write_text("index.html\n.env\n")
    storage.add_page(storage.Page(
        page_id="envblock",
        source=src,
        type="static",
        is_public=True,
    ))
    r = client.get("/p/envblock/.env")
    assert r.status_code in (403, 404)


# --- Tailnet-only invariant (no-password pages are blocked over the tunnel) ---

_TUNNEL_HDR = {"CF-Connecting-IP": "203.0.113.7", "CF-Ray": "abc-DFW"}


def _mk_static(drop_home, tmp_path, pid, *, password_hash="", is_public=False):
    src = tmp_path / f"{pid}.html"
    src.write_text(f"<h1>{pid}</h1>")
    storage.add_page(storage.Page(
        page_id=pid, source=src, type="static",
        password_hash=password_hash, is_public=is_public,
    ))


def test_tailnet_only_page_blocked_over_tunnel(client, drop_home, tmp_path):
    # No password, not public → tailnet-only.
    _mk_static(drop_home, tmp_path, "tnonly")
    # Served fine over the tailnet (no CF-* headers).
    assert client.get("/p/tnonly/").status_code == 200
    # A request stamped by the Cloudflare tunnel gets a plain 404.
    r = client.get("/p/tnonly/", headers=_TUNNEL_HDR)
    assert r.status_code == 404


def test_public_page_served_over_tunnel(client, drop_home, tmp_path):
    # --public → no password but explicitly reachable externally.
    _mk_static(drop_home, tmp_path, "pubpage", is_public=True)
    r = client.get("/p/pubpage/", headers=_TUNNEL_HDR)
    assert r.status_code == 200


def test_password_page_reachable_over_tunnel_behind_login(client, drop_home, tmp_path):
    # A password page IS exposed externally — it just demands the password
    # (401 login form), not a 404.
    _mk_static(drop_home, tmp_path, "pwpage",
               password_hash=auth.hash_password("pw"))
    r = client.get("/p/pwpage/", headers=_TUNNEL_HDR)
    assert r.status_code == 401


def test_tunnel_cannot_login_to_tailnet_only_page(client, drop_home, tmp_path):
    # Even a POST (login attempt) to a tailnet-only page over the tunnel 404s.
    _mk_static(drop_home, tmp_path, "tnpost")
    r = client.post("/p/tnpost/", data={"password": "x"}, headers=_TUNNEL_HDR)
    assert r.status_code == 404


# ---- External dashboard behind master TOTP ----


def test_external_dashboard_404_when_otp_disabled(client, drop_home):
    # Unchanged default: the dashboard is tailnet-only over the tunnel.
    assert client.get("/", headers=_TUNNEL_HDR).status_code == 404


def test_external_dashboard_shows_code_form_when_enabled(client, drop_home):
    otp.enable()
    r = client.get("/", headers=_TUNNEL_HDR)
    assert r.status_code == 401
    assert 'name="code"' in r.get_data(as_text=True)


def test_external_dashboard_opens_with_valid_code(client, drop_home):
    server._ip_limiter._attempts.clear()
    server._global_limiter._attempts.clear()
    s = otp.enable()
    r = client.post("/", data={"code": pyotp.TOTP(s).now()}, headers=_TUNNEL_HDR)
    assert r.status_code == 303
    assert "drop_otp" in r.headers.get("Set-Cookie", "")


def test_external_dashboard_rejects_bad_code(client, drop_home):
    server._ip_limiter._attempts.clear()
    server._global_limiter._attempts.clear()
    otp.enable()
    r = client.post("/", data={"code": "000000"}, headers=_TUNNEL_HDR)
    assert r.status_code == 401
    assert 'name="code"' in r.get_data(as_text=True)


def test_external_dashboard_opens_with_valid_cookie(client, drop_home):
    s = otp.enable()
    client.set_cookie("drop_otp", otp.cookie_token(s))
    r = client.get("/", headers=_TUNNEL_HDR)
    assert r.status_code == 200


def test_external_dashboard_404_when_disabled_even_with_cookie(client, drop_home):
    s = otp.enable()
    tok = otp.cookie_token(s)
    otp.disable()
    client.set_cookie("drop_otp", tok)
    assert client.get("/", headers=_TUNNEL_HDR).status_code == 404


def test_otp_login_rate_limited(client, drop_home):
    server._ip_limiter._attempts.clear()
    server._global_limiter._attempts.clear()
    otp.enable()
    for _ in range(5):
        client.post("/", data={"code": "000000"}, headers=_TUNNEL_HDR)
    assert client.post("/", data={"code": "000000"}, headers=_TUNNEL_HDR).status_code == 429


def test_page_otp_attempts_share_global_bucket(client, drop_home, tmp_path):
    # Master-code guesses via page login forms draw on the SAME __otp__ bucket
    # as the dashboard, so the brute-force budget does not scale with the number
    # of shared page IDs an attacker knows.
    server._ip_limiter._attempts.clear()
    server._global_limiter._attempts.clear()
    otp.enable()
    _mk_static(drop_home, tmp_path, "pbkA", password_hash=auth.hash_password("pw"))
    _mk_static(drop_home, tmp_path, "pbkB", password_hash=auth.hash_password("pw"))
    for _ in range(5):
        client.post("/p/pbkA/", data={"code": "000000"}, headers=_TUNNEL_HDR)
    # 6th master-code attempt, on a DIFFERENT page, is already over the shared cap.
    r = client.post("/p/pbkB/", data={"code": "000000"}, headers=_TUNNEL_HDR)
    assert r.status_code == 429


def test_wrong_text_password_does_not_burn_otp_bucket(client, drop_home, tmp_path):
    # A non-numeric wrong password must not consume the shared __otp__ budget,
    # else spamming a page's password would DoS the owner's own code logins.
    server._ip_limiter._attempts.clear()
    server._global_limiter._attempts.clear()
    otp.enable()
    _mk_static(drop_home, tmp_path, "pbkC", password_hash=auth.hash_password("pw"))
    for _ in range(5):
        client.post("/p/pbkC/", data={"password": "wrongtext"}, headers=_TUNNEL_HDR)
    # The dashboard's code login still has its full __otp__ budget (401, not 429).
    r = client.post("/", data={"code": "000000"}, headers=_TUNNEL_HDR)
    assert r.status_code == 401


# ---- Tailnet enroll endpoint /_index-otp ----


def test_index_otp_begin_returns_secret_but_not_enabled(client, drop_home):
    r = client.post("/_index-otp", json={"action": "begin"})
    assert r.status_code == 200
    body = r.get_json()
    assert body["pending"] is True and body["enabled"] is False
    assert body["uri"].startswith("otpauth://totp/")
    assert "<svg" in body["qr_svg"]
    assert body["secret"]
    assert not otp.is_enabled()          # NOT active until confirmed


def test_index_otp_confirm_with_valid_code_enables(client, drop_home, monkeypatch):
    import pyotp
    from drop import server as srv
    monkeypatch.setattr(srv, "_external_base", lambda: "https://mythic-drop.powrd.cc")
    secret = client.post("/_index-otp", json={"action": "begin"}).get_json()["secret"]
    code = pyotp.TOTP(secret).now()
    r = client.post("/_index-otp", json={"action": "confirm", "code": code})
    body = r.get_json()
    assert body["enabled"] is True
    assert body["connect_url"].startswith("https://mythic-drop.powrd.cc/")
    assert otp.is_enabled()


def test_index_otp_confirm_bad_code_stays_disabled(client, drop_home):
    client.post("/_index-otp", json={"action": "begin"})
    r = client.post("/_index-otp", json={"action": "confirm", "code": "000000"})
    assert r.get_json()["enabled"] is False
    assert not otp.is_enabled()


def test_index_otp_endpoint_disables(client, drop_home):
    s = otp.enable()
    r = client.post("/_index-otp", json={"action": "off", "code": pyotp.TOTP(s).now()})
    assert r.status_code == 200
    assert r.get_json()["enabled"] is False
    assert not otp.is_enabled()


def test_index_otp_endpoint_404_external(client, drop_home):
    assert client.post("/_index-otp", json={"action": "begin"},
                       headers=_TUNNEL_HDR).status_code == 404


def test_index_otp_endpoint_gated_by_index_password(client, drop_home):
    (Path(drop_home) / "index.hash").write_text(auth.hash_password("pw"))
    # No auth cookie → management refused.
    assert client.post("/_index-otp", json={"action": "begin"}).status_code in (401, 404)
    assert not otp.is_enabled()


def test_dashboard_has_otp_control(client, drop_home):
    (Path(drop_home) / "gallery.on").write_text("on\n")
    assert "_index-otp" in client.get("/").get_data(as_text=True)


# ---- Shared-page owner-bypass via master TOTP ----


def test_external_page_opens_with_otp_cookie(client, drop_home, tmp_path):
    s = otp.enable()
    _mk_static(drop_home, tmp_path, "pgotp", password_hash=auth.hash_password("secret-pw"))
    client.set_cookie("drop_otp", otp.cookie_token(s))
    assert client.get("/p/pgotp/", headers=_TUNNEL_HDR).status_code == 200


def test_external_download_opens_with_otp_cookie(client, drop_home, tmp_path):
    s = otp.enable()
    _mk_static(drop_home, tmp_path, "pgdl", password_hash=auth.hash_password("secret-pw"))
    client.set_cookie("drop_otp", otp.cookie_token(s))
    assert client.get("/_download/pgdl", headers=_TUNNEL_HDR).status_code == 200


def test_external_page_login_accepts_totp(client, drop_home, tmp_path):
    server._ip_limiter._attempts.clear()
    server._global_limiter._attempts.clear()
    s = otp.enable()
    _mk_static(drop_home, tmp_path, "pgtotp", password_hash=auth.hash_password("secret-pw"))
    r = client.post("/p/pgtotp/", data={"code": pyotp.TOTP(s).now()}, headers=_TUNNEL_HDR)
    assert r.status_code == 303
    assert "drop_otp" in r.headers.get("Set-Cookie", "")


def test_page_login_form_shows_otp_when_enabled(client, drop_home, tmp_path):
    otp.enable()
    _mk_static(drop_home, tmp_path, "pgf1", password_hash=auth.hash_password("secret-pw"))
    assert 'name="code"' in client.get("/p/pgf1/", headers=_TUNNEL_HDR).get_data(as_text=True)


def test_page_login_form_hides_otp_when_disabled(client, drop_home, tmp_path):
    _mk_static(drop_home, tmp_path, "pgf2", password_hash=auth.hash_password("secret-pw"))
    assert 'name="code"' not in client.get("/p/pgf2/", headers=_TUNNEL_HDR).get_data(as_text=True)


def test_page_cookie_ignored_when_otp_disabled(client, drop_home, tmp_path):
    s = otp.enable()
    tok = otp.cookie_token(s)
    _mk_static(drop_home, tmp_path, "pgf3", password_hash=auth.hash_password("secret-pw"))
    otp.disable()
    client.set_cookie("drop_otp", tok)
    assert client.get("/p/pgf3/", headers=_TUNNEL_HDR).status_code == 401


def test_tailnet_only_page_still_404_with_otp(client, drop_home, tmp_path):
    s = otp.enable()
    _mk_static(drop_home, tmp_path, "privotp")  # state A: no password, not public
    client.set_cookie("drop_otp", otp.cookie_token(s))
    assert client.get("/p/privotp/", headers=_TUNNEL_HDR).status_code == 404


def test_page_still_opens_with_its_own_password(client, drop_home, tmp_path):
    server._ip_limiter._attempts.clear()
    server._global_limiter._attempts.clear()
    otp.enable()
    _mk_static(drop_home, tmp_path, "pgpw", password_hash=auth.hash_password("secret-pw"))
    r = client.post("/p/pgpw/", data={"password": "secret-pw"}, headers=_TUNNEL_HDR)
    assert r.status_code == 303
    assert "drop_auth_pgpw" in r.headers.get("Set-Cookie", "")


# ---- Gallery thumbnails (/_thumb + img-vs-iframe) ----

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _write_png(path):
    import pymupdf
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 400, 300))
    pix.clear_with(210)
    pix.save(str(path))


def test_thumb_served_for_image_page(client, drop_home, tmp_path):
    img = tmp_path / "p.png"
    _write_png(img)
    storage.add_page(storage.Page(page_id="imgp", source=img, type="static", is_public=True))
    r = client.get("/_thumb/imgp")
    assert r.status_code == 200 and r.data[:8] == _PNG_MAGIC


def test_thumb_404_over_tunnel(client, drop_home, tmp_path):
    img = tmp_path / "p.png"
    _write_png(img)
    storage.add_page(storage.Page(page_id="imgt", source=img, type="static", is_public=True))
    assert client.get("/_thumb/imgt", headers=_TUNNEL_HDR).status_code == 404


def test_thumb_over_tunnel_ok_for_otp_owner(client, drop_home, tmp_path):
    img = tmp_path / "p.png"
    _write_png(img)
    storage.add_page(storage.Page(page_id="imgo", source=img, type="static", is_public=True))
    s = otp.enable()
    client.set_cookie("drop_otp", otp.cookie_token(s))
    assert client.get("/_thumb/imgo", headers=_TUNNEL_HDR).status_code == 200


def test_thumb_404_for_missing_page(client, drop_home):
    assert client.get("/_thumb/nope").status_code == 404


def test_thumb_does_not_wait_on_busy_render(client, drop_home, tmp_path, monkeypatch):
    # #10: /_thumb renders single-flight + non-blocking (shared guard with /_og).
    # While a render holds the lock, a gallery card hitting /_thumb must NOT park
    # a worker thread behind chromium — it 404s (gallery falls back to iframe).
    from drop import thumbs
    calls = []
    monkeypatch.setattr(thumbs, "can_thumb", lambda page: True)
    monkeypatch.setattr(thumbs, "is_fresh", lambda page: False)
    monkeypatch.setattr(thumbs, "render", lambda page, base: calls.append(page.page_id))
    storage.add_page(storage.Page(page_id="busyt", source=tmp_path / "x", type="static"))
    assert server._og_render_lock.acquire(blocking=False)
    try:
        r = client.get("/_thumb/busyt")
    finally:
        server._og_render_lock.release()
    assert r.status_code == 404 and calls == []   # no thread parked behind chromium


def test_gallery_app_card_links_out_not_to_p_route(client, drop_home, tmp_path):
    # #19: an app is not served under /p/<id>/ (that 404s) — its card must link
    # to the app's real URL (host:port here, no runtime tunnel) and must not
    # embed a /p/<id>/ iframe or /_thumb (apps can't thumb).
    storage.add_page(storage.Page(
        page_id="appcard", source=tmp_path / "a", type="app", name="myapp", port=7799))
    (Path(drop_home) / "gallery.on").write_text("on\n")
    body = client.get("/?view=preview").get_data(as_text=True)
    assert ":7799/" in body                       # links to the app's real port
    assert "/p/appcard/" not in body              # not the static (404) route
    assert "/_thumb/appcard" not in body          # no thumb for an app
    assert "app-tile" in body                      # placeholder tile, not an iframe


def test_app_url_prefers_tunnel(client, drop_home, tmp_path, monkeypatch):
    from drop import runtime
    storage.add_page(storage.Page(
        page_id="apptun", source=tmp_path / "a", type="app", port=7799))
    runtime.save_runtime(runtime.PageRuntime(
        page_id="apptun", app_pid=1, tunnel_url="https://x.trycloudflare.com"))
    with server.app.test_request_context("/"):
        page = storage.get_page_exact("apptun")
        assert server._page_url("apptun", page) == "https://x.trycloudflare.com"


def test_app_url_empty_when_external_without_tunnel(client, drop_home, tmp_path):
    # #5: over the public tunnel an app with no tunnel_url has no reachable URL —
    # _app_url returns "" (no dead http://<public-domain>:<port>/ link, no
    # internal-port leak), rather than a broken mixed-content link.
    storage.add_page(storage.Page(
        page_id="appext", source=tmp_path / "a", type="app", port=7799))
    with server.app.test_request_context("/", headers=_TUNNEL_HDR):
        page = storage.get_page_exact("appext")
        assert server._app_url("appext", page) == ""


def test_gallery_uses_img_for_image_page(client, drop_home, tmp_path):
    img = tmp_path / "p.png"
    _write_png(img)
    storage.add_page(storage.Page(page_id="galimg", source=img, type="static", is_public=True))
    (Path(drop_home) / "gallery.on").write_text("on\n")
    body = client.get("/?view=preview").get_data(as_text=True)
    assert "/_thumb/galimg" in body and "<img" in body


def test_gallery_falls_back_to_iframe_when_no_thumb(client, drop_home, tmp_path, monkeypatch):
    from drop import thumbs
    monkeypatch.setattr(thumbs, "find_browser", lambda: None)
    _mk_static(drop_home, tmp_path, "galhtml", is_public=True)  # HTML page
    (Path(drop_home) / "gallery.on").write_text("on\n")
    body = client.get("/?view=preview").get_data(as_text=True)
    assert "<iframe" in body and "/_thumb/galhtml" not in body


def test_gallery_img_falls_back_to_iframe_on_render_failure(client, drop_home, tmp_path):
    # A thumbable card's <img> must carry a fallback to the live iframe so a
    # later render failure (404 on /_thumb) shows the iframe, not a broken image.
    img = tmp_path / "p.png"
    _write_png(img)
    storage.add_page(storage.Page(page_id="galfb", source=img, type="static", is_public=True))
    (Path(drop_home) / "gallery.on").write_text("on\n")
    body = client.get("/?view=preview").get_data(as_text=True)
    assert "/_thumb/galfb" in body
    assert "onerror=" in body
    assert "data-fallback=" in body and "iframe" in body.lower()


def test_thumb_serves_cached_png_without_browser(client, drop_home, tmp_path, monkeypatch):
    # A thumb cached while a browser existed must still be served after the browser
    # is gone (disk-cleanup wipes it) — don't 404 a PNG that sits on disk.
    from drop import thumbs
    monkeypatch.setattr(thumbs, "find_browser", lambda: None)  # browser gone
    _mk_static(drop_home, tmp_path, "cachedhtml", is_public=True)  # HTML page, not a doc file
    tp = thumbs.thumb_path("cachedhtml")
    tp.parent.mkdir(parents=True, exist_ok=True)
    _write_png(tp)
    r = client.get("/_thumb/cachedhtml")
    assert r.status_code == 200 and r.data[:8] == _PNG_MAGIC


def test_gallery_uses_img_when_cached_thumb_exists_without_browser(client, drop_home, tmp_path, monkeypatch):
    from drop import thumbs
    monkeypatch.setattr(thumbs, "find_browser", lambda: None)
    _mk_static(drop_home, tmp_path, "cachedgal", is_public=True)  # HTML page
    tp = thumbs.thumb_path("cachedgal")
    tp.parent.mkdir(parents=True, exist_ok=True)
    _write_png(tp)
    (Path(drop_home) / "gallery.on").write_text("on\n")
    body = client.get("/?view=preview").get_data(as_text=True)
    assert "/_thumb/cachedgal" in body  # <img>, not the live-iframe fallback


def test_thumb_requires_exact_id_not_name(client, drop_home, tmp_path):
    # #2: /_thumb matches the exact page_id only (the dashboard always builds
    # /_thumb/<page_id>). A by-name match would be an enumeration vector.
    img = tmp_path / "p.png"
    _write_png(img)
    storage.add_page(storage.Page(page_id="thumbid", source=img, type="static",
                                  name="prettyname", is_public=True))
    assert client.get("/_thumb/thumbid").data[:8] == _PNG_MAGIC   # exact id → served
    assert client.get("/_thumb/prettyname").status_code == 404    # name → not resolved


# ---- Gallery (drop gallery on) ----

def _enable_gallery(drop_home):
    (Path(drop_home) / "gallery.on").write_text("on\n")


def test_gallery_preview_grid(client, drop_home, tmp_path):
    _mk_static(drop_home, tmp_path, "galp1", is_public=True)
    _enable_gallery(drop_home)
    client.set_cookie("drop_index_auth", auth.sign_cookie("index", _enable_index(drop_home)))
    body = client.get("/").data.decode()
    assert 'class="grid"' in body     # preview is the default view (grid, not <ul>)
    assert "/p/galp1/" in body
    assert "Preview" in body and "List" in body   # the toggle


def test_gallery_list_view(client, drop_home, tmp_path):
    _mk_static(drop_home, tmp_path, "galp2", is_public=True)
    _enable_gallery(drop_home)
    client.set_cookie("drop_index_auth", auth.sign_cookie("index", _enable_index(drop_home)))
    body = client.get("/?view=list").data.decode()
    assert "<iframe" not in body
    assert "<ul>" in body and "/p/galp2/" in body


def test_gallery_enumerates_on_tailnet_without_password(client, drop_home, tmp_path):
    # Gallery on, no index password, tailnet → enumerates (previews) freely.
    _mk_static(drop_home, tmp_path, "galtn", is_public=True)
    _enable_gallery(drop_home)
    body = client.get("/").data.decode()
    assert 'class="thumb"' in body    # preview media present (img or iframe)
    assert "/p/galtn/" in body


def test_share_control_in_gallery_grid(client, drop_home, tmp_path):
    _mk_static(drop_home, tmp_path, "shg1", is_public=True)
    _enable_gallery(drop_home)
    body = client.get("/").data.decode()
    assert 'data-overflow="shg1"' in body          # ⋯ → menu with Share…
    assert body.count("drop-share-asset") == 1


def test_share_control_in_gallery_list(client, drop_home, tmp_path):
    _mk_static(drop_home, tmp_path, "shg2", is_public=True)
    _enable_gallery(drop_home)
    body = client.get("/?view=list").data.decode()
    assert 'data-overflow="shg2"' in body
    assert "drop-share-asset" in body


def test_share_control_in_plain_list(client, drop_home, tmp_path):
    # gallery OFF → plain index list still carries the per-page ⋯ control + asset
    _mk_static(drop_home, tmp_path, "shg3", is_public=True)
    body = client.get("/").data.decode()
    assert 'data-overflow="shg3"' in body
    assert "drop-share-asset" in body


def test_gallery_404_over_tunnel(client, drop_home, tmp_path):
    # The gallery is still a tailnet-only surface — 404 over the tunnel.
    _mk_static(drop_home, tmp_path, "galext", is_public=True)
    _enable_gallery(drop_home)
    r = client.get("/", headers=_TUNNEL_HDR)
    assert r.status_code == 404


# ---- Secret dashboard path (drop index-path) ----

def _set_index_path(drop_home, segment):
    (Path(drop_home) / "index_path").write_text(segment + "\n")


def test_secret_path_moves_dashboard(client, drop_home, tmp_path):
    _mk_static(drop_home, tmp_path, "secretp", is_public=True)
    _set_index_path(drop_home, "dash-xyz")
    # / is gone
    assert client.get("/").status_code == 404
    # dashboard lives at the secret path, enumerates on tailnet
    r = client.get("/dash-xyz/")
    assert r.status_code == 200
    assert "/p/secretp/" in r.data.decode()


def test_secret_path_wrong_token_404(client, drop_home, tmp_path):
    _mk_static(drop_home, tmp_path, "secretp2", is_public=True)
    _set_index_path(drop_home, "dash-xyz")
    assert client.get("/wrong-token/").status_code == 404


def test_back_bar_points_to_secret_path(client, drop_home, tmp_path):
    _set_index_path(drop_home, "dash-xyz")
    src = tmp_path / "pg.html"
    src.write_text("<html><body><p>c</p></body></html>")
    storage.add_page(storage.Page(page_id="bbsecret", source=src, type="static",
                                  name="pg", is_public=True))
    body = client.get("/p/bbsecret/pg/").data.decode()
    assert "← drop" in body
    assert 'href="/dash-xyz/"' in body
    assert 'href="/"' not in body


def test_back_bar_injected_by_default(client, drop_home, tmp_path):
    # Per-page, default ON — independent of the gallery flag.
    src = tmp_path / "pg.html"
    src.write_text("<html><body><p>content</p></body></html>")
    storage.add_page(storage.Page(page_id="bbpage", source=src, type="static",
                                  name="pg", is_public=True))
    body = client.get("/p/bbpage/pg/").data.decode()
    assert "← drop" in body
    assert 'href="/"' in body
    assert "<p>content</p>" in body            # original markup preserved


def test_back_bar_suppressed_per_page(client, drop_home, tmp_path):
    # back_bar=False on the page → no injection, even though it's HTML.
    src = tmp_path / "pg2.html"
    src.write_text("<html><body><p>content</p></body></html>")
    storage.add_page(storage.Page(page_id="bbpage2", source=src, type="static",
                                  name="pg2", is_public=True, back_bar=False))
    body = client.get("/p/bbpage2/pg2/").data.decode()
    assert "← drop" not in body
    assert "<p>content</p>" in body


def test_share_control_on_page_bar(client, drop_home, tmp_path):
    # Tailnet GET of an HTML page carries the Share trigger + asset wired to /_share.
    src = tmp_path / "pg.html"
    src.write_text("<html><body><p>content</p></body></html>")
    storage.add_page(storage.Page(page_id="shbar", source=src, type="static",
                                  name="pg", is_public=True))
    body = client.get("/p/shbar/pg/").data.decode()
    assert 'data-share-trigger="shbar"' in body
    assert 'title="Share"' in body               # icon trigger (square+up-arrow)
    assert "/_share/" in body
    assert "drop-share-asset" in body            # the injected CSS+JS asset marker


def test_share_control_gated_by_index_password(client, drop_home, tmp_path):
    # With an index password set, the injected Share control is withheld from a
    # viewer who lacks the index cookie (the ← drop nav bar still shows).
    src = tmp_path / "pg.html"
    src.write_text("<html><body><p>content</p></body></html>")
    storage.add_page(storage.Page(page_id="shgate", source=src, type="static",
                                  name="pg", is_public=True))
    h = auth.hash_password("idxpw")
    (Path(drop_home) / "index.hash").write_text(h)
    body = client.get("/p/shgate/pg/").data.decode()
    assert "← drop" in body                       # nav bar stays
    assert "data-share-trigger" not in body       # but no Share management
    assert "drop-share-asset" not in body
    client.set_cookie("drop_index_auth", auth.sign_cookie("index", h))
    body2 = client.get("/p/shgate/pg/").data.decode()
    assert 'data-share-trigger="shgate"' in body2  # with the index cookie, present


def test_share_control_absent_over_tunnel(client, drop_home, tmp_path):
    src = tmp_path / "pg2.html"
    src.write_text("<html><body><p>content</p></body></html>")
    storage.add_page(storage.Page(page_id="shbar2", source=src, type="static",
                                  name="pg2", is_public=True))
    body = client.get("/p/shbar2/pg2/", headers=_TUNNEL_HDR).data.decode()
    assert "data-share-trigger" not in body
    assert "drop-share-asset" not in body
    assert "<p>content</p>" in body


def test_back_bar_not_injected_over_tunnel(client, drop_home, tmp_path):
    # A page shared out (public) stays clean over the tunnel: no '← drop' bar,
    # since the dashboard is 404 externally anyway.
    src = tmp_path / "shared.html"
    src.write_text("<html><body><p>content</p></body></html>")
    storage.add_page(storage.Page(page_id="bbshared", source=src, type="static",
                                  name="shared", is_public=True))
    # tailnet: bar present
    assert "← drop" in client.get("/p/bbshared/shared/").data.decode()
    # tunnel: bar gone, content intact
    body = client.get("/p/bbshared/shared/", headers=_TUNNEL_HDR).data.decode()
    assert "← drop" not in body
    assert "<p>content</p>" in body


def test_non_html_streams_raw_externally_and_via_raw_query(client, drop_home, tmp_path):
    # Non-HTML is wrapped in the pill shell on the tailnet (see test_view_shell),
    # but the raw bytes never get a bar: over the public tunnel it streams as-is,
    # and on the tailnet ?raw=1 streams as-is (what the shell's embed loads).
    src = tmp_path / "data.json"
    src.write_text('{"a":1}')
    storage.add_page(storage.Page(page_id="bbjson", source=src, type="static",
                                  name="d", is_public=True))
    ext = client.get("/p/bbjson/d/",
                     headers={"CF-Connecting-IP": "203.0.113.1", "CF-Ray": "r-1"})
    assert "← drop" not in ext.data.decode()
    assert '{"a":1}' in ext.data.decode()
    raw = client.get("/p/bbjson/d/?raw=1")
    assert "← drop" not in raw.data.decode()
    assert '{"a":1}' in raw.data.decode()


# Share + Download icons (Task 3)

def test_bar_has_share_and_download_icons(client, drop_home, tmp_path):
    src = tmp_path / "pg.html"
    src.write_text("<html><body><h1>hi</h1></body></html>")
    storage.add_page(storage.Page(page_id="pg", source=src, type="static"))
    body = client.get("/p/pg/").get_data(as_text=True)
    assert 'href="/_download/pg"' in body
    assert "M6 11v8" in body                      # share icon path present
    assert body.index("/_download/pg") < body.index('data-share-trigger="pg"')


def test_gallery_list_download_only_for_static(client, drop_home, tmp_path):
    # Download lives in the card's ⋯ menu, offered only when the ⋯ carries
    # data-dl — set for static pages, not for apps (no download).
    s = tmp_path / "s.html"
    s.write_text("<h1>s</h1>")
    storage.add_page(storage.Page(page_id="stat", source=s, type="static"))
    storage.add_page(storage.Page(
        page_id="app1", source=tmp_path / "app1", type="app", run_cmd="sleep 1"))
    body = client.get("/?view=list").get_data(as_text=True)
    assert 'data-overflow="stat" data-dl="1"' in body
    assert 'data-overflow="app1" data-dl="1"' not in body   # apps: no download


def test_gallery_cards_have_trash_and_overflow(client, drop_home, tmp_path):
    (drop_home / "gallery.on").touch()
    s = tmp_path / "s.html"
    s.write_text("<h1>s</h1>")
    storage.add_page(storage.Page(page_id="stat", source=s, type="static"))
    body = client.get("/?view=preview").get_data(as_text=True)
    assert 'class="thumb"' in body                # really the preview grid (img or iframe media)
    assert 'data-trash="stat"' in body            # trash on the card
    assert 'data-overflow="stat"' in body         # ⋯ opens the instant menu
    # Download is in the ⋯ menu now, not a direct card icon.
    assert 'class="ds-download" href="/_download/stat"' not in body


# Date sort (Task 4)

def _dated(tmp_path, pid, ts):
    s = tmp_path / f"{pid}.html"
    s.write_text("x")
    storage.add_page(storage.Page(page_id=pid, source=s, type="static", created_at=ts))


def _three_dated(tmp_path):
    _dated(tmp_path, "old", "2026-01-01T00:00:00+00:00")
    _dated(tmp_path, "mid", "2026-06-01T00:00:00+00:00")
    _dated(tmp_path, "new", "2026-12-01T00:00:00+00:00")


def test_sort_desc_is_default_newest_first(client, drop_home, tmp_path):
    _three_dated(tmp_path)
    body = client.get("/").get_data(as_text=True)
    assert body.index("/p/new/") < body.index("/p/mid/") < body.index("/p/old/")


def test_sort_asc_oldest_first(client, drop_home, tmp_path):
    _three_dated(tmp_path)
    body = client.get("/?sort=asc").get_data(as_text=True)
    assert body.index("/p/old/") < body.index("/p/mid/") < body.index("/p/new/")


def test_sort_applies_in_gallery(client, drop_home, tmp_path):
    (drop_home / "gallery.on").touch()
    _three_dated(tmp_path)
    body = client.get("/?view=preview&sort=asc").get_data(as_text=True)
    assert body.index("/p/old/") < body.index("/p/new/")


def test_sort_control_links_preserve_view(client, drop_home, tmp_path):
    (drop_home / "gallery.on").touch()
    _three_dated(tmp_path)
    body = client.get("/?view=list").get_data(as_text=True)
    assert "sort=asc" in body and "view=list" in body


# Dark theme (Task 5)

def test_dashboard_follows_browser_theme(client, drop_home, tmp_path):
    (drop_home / "gallery.on").touch()
    s = tmp_path / "s.html"
    s.write_text("<h1>s</h1>")
    storage.add_page(storage.Page(page_id="t", source=s, type="static"))
    body = client.get("/?view=preview").get_data(as_text=True)
    assert "color-scheme" in body and "light dark" in body
    assert "Canvas" in body                       # system colors in use
    assert "background:#fff" not in body          # no hardcoded light surface


def test_dashboard_toggles_have_no_blue(client, drop_home, tmp_path):
    s = tmp_path / "s.html"
    s.write_text("<h1>s</h1>")
    storage.add_page(storage.Page(page_id="t", source=s, type="static"))
    body = client.get("/?view=list").get_data(as_text=True)
    assert "#0366d6" not in body                   # old toggle/link blue gone


def test_share_asset_has_theme_sampling(client, drop_home, tmp_path):
    src = tmp_path / "pg.html"
    src.write_text("<html><body><p>c</p></body></html>")
    storage.add_page(storage.Page(page_id="pg", source=src, type="static"))
    body = client.get("/p/pg/").get_data(as_text=True)
    assert "--ds-ink" in body and "getComputedStyle" in body


# Markdown rendering (Task 2)

def test_md_page_renders_to_html_with_bar(client, drop_home, tmp_path):
    src = tmp_path / "doc.md"
    src.write_text("# Hello\n\ntext")
    storage.add_page(storage.Page(page_id="md1", source=src, type="static"))
    r = client.get("/p/md1/")
    assert r.status_code == 200
    assert r.headers["Content-Type"].startswith("text/html")
    body = r.get_data(as_text=True)
    assert "<h1>Hello</h1>" in body and "← drop" in body


def test_md_page_renders_without_bar_over_tunnel(client, drop_home, tmp_path):
    src = tmp_path / "doc.md"
    src.write_text("# Hello")
    storage.add_page(storage.Page(page_id="md2", source=src, type="static", is_public=True))
    body = client.get("/p/md2/", headers={"CF-Ray": "x", "CF-Connecting-IP": "1.2.3.4"}).get_data(as_text=True)
    assert "<h1>Hello</h1>" in body and "← drop" not in body


def test_md_inside_folder_renders(client, drop_home, tmp_path):
    d = tmp_path / "site"
    d.mkdir()
    (d / "index.html").write_text("<h1>idx</h1>")
    (d / "doc.md").write_text("# Sub")
    (d / ".drop-publish").write_text("index.html\ndoc.md\n")
    storage.add_page(storage.Page(page_id="fold", source=d, type="static", name="site"))
    body = client.get("/p/fold/site/doc.md").get_data(as_text=True)
    assert "<h1>Sub</h1>" in body


# --- Security hardening (Fable review → v2.23.0) ---

def test_http_requires_exact_page_id_not_prefix_or_name(client, drop_home, tmp_path):
    # #2: the 16-char page_id is the secret. HTTP routes must match it EXACTLY —
    # a unique-prefix or name match would let the tunnel enumerate every page.
    src = tmp_path / "report.html"
    src.write_text("<h1>secret-body</h1>")
    storage.add_page(storage.Page(
        page_id="abcdefgh12345678", source=src, type="static",
        name="report", is_public=True,   # state C: public, servable over tunnel
    ))
    ext = {"CF-Ray": "x", "CF-Connecting-IP": "1.2.3.4"}
    assert client.get("/p/abcdefgh12345678/", headers=ext).status_code == 200
    assert client.get("/p/a/", headers=ext).status_code == 404          # prefix
    assert client.get("/p/report/", headers=ext).status_code == 404     # name
    # /_download of a prefix must also 404 (same enumeration vector)
    assert client.get("/_download/abcdefgh", headers=ext).status_code == 404


def test_index_otp_off_requires_code_when_enabled(client, drop_home):
    # #4a: turning the master TOTP off must prove ownership with a current code,
    # so page JS / the /_og render can't silently disable (or clear→re-enroll) it.
    s = otp.enable()
    r = client.post("/_index-otp", json={"action": "off"})
    assert r.json["enabled"] is True and otp.is_enabled()          # no code → refused
    client.post("/_index-otp", json={"action": "off", "code": "000000"})
    assert otp.is_enabled()                                         # wrong code → refused
    r = client.post("/_index-otp", json={"action": "off", "code": pyotp.TOTP(s).now()})
    assert r.json["enabled"] is False and not otp.is_enabled()      # right code → disabled


def test_management_rejects_requests_from_served_page(client, drop_home, tmp_path):
    # #4b: a served page's JS (Referer /p/<id>/…), incl. the /_og chromium
    # render of it, must not be able to drive /_index-otp or /_share.
    src = tmp_path / "s.html"
    src.write_text("x")
    storage.add_page(storage.Page(page_id="mgmtpage00000000", source=src,
                                  type="static", is_public=True))
    page_ref = {"Referer": "http://host/p/mgmtpage00000000/"}
    assert client.post("/_index-otp", json={"action": "begin"},
                       headers=page_ref).status_code == 404
    assert client.post("/_share/mgmtpage00000000", json={"action": "unshare"},
                       headers={"Referer": "http://h/p/mgmtpage00000000/x.html"}
                       ).status_code == 404
    # Dashboard-initiated (no /p/ Referer) still works.
    assert client.post("/_index-otp", json={"action": "begin"}).status_code == 200


def test_render_marker_omits_owner_pills(client, drop_home, tmp_path):
    # #23: the public /_og render must not bake the owner back-bar/pills into the
    # thumbnail. ?_render=1 (used only by the internal renderer) suppresses them.
    src = tmp_path / "r.html"
    src.write_text("<html><body>hi</body></html>")
    storage.add_page(storage.Page(page_id="rendermark000000", source=src,
                                  type="static", is_public=True))
    normal = client.get("/p/rendermark000000/").get_data(as_text=True)
    assert "ds-float" in normal                       # pills present normally
    rendered = client.get("/p/rendermark000000/?_render=1").get_data(as_text=True)
    assert "ds-float" not in rendered and "← drop" not in rendered
