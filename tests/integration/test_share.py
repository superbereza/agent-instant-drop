"""Integration tests for the tailnet-only /_share endpoint (Share control)."""

from pathlib import Path

import pytest

from drop import storage, server, auth


@pytest.fixture
def client(drop_home):
    server.app.config["TESTING"] = True
    return server.app.test_client()


_TUNNEL_HDR = {"CF-Connecting-IP": "203.0.113.7", "CF-Ray": "abc-DFW"}


def _mk(drop_home, tmp_path, pid, *, password_hash="", password="", is_public=False, name=""):
    src = tmp_path / f"{pid}.html"
    src.write_text(f"<h1>{pid}</h1>")
    storage.add_page(storage.Page(
        page_id=pid, source=src, type="static", name=name,
        password_hash=password_hash, password=password, is_public=is_public,
    ))


# ---- GET /_share state + tailnet gate (Task 3) ----

def test_share_info_tailnet_only_state(client, drop_home, tmp_path):
    _mk(drop_home, tmp_path, "s1")                       # no pw, not public
    r = client.get("/_share/s1")
    assert r.status_code == 200
    assert r.json["state"] == "A"
    assert r.json["tailnet_url"].endswith("/p/s1/")


def test_share_info_password_known_false_for_legacy(client, drop_home, tmp_path):
    _mk(drop_home, tmp_path, "s2", password_hash=auth.hash_password("pw"))  # password=""
    j = client.get("/_share/s2").json
    assert j["state"] == "B"
    assert j["password_known"] is False
    assert not j.get("password")


def test_share_info_password_known_true(client, drop_home, tmp_path):
    _mk(drop_home, tmp_path, "s2b", password_hash=auth.hash_password("pw"), password="pw")
    j = client.get("/_share/s2b").json
    assert j["state"] == "B"
    assert j["password_known"] is True
    assert j["password"] == "pw"


def test_share_info_public_state(client, drop_home, tmp_path):
    _mk(drop_home, tmp_path, "s2c", is_public=True)
    assert client.get("/_share/s2c").json["state"] == "C"


def test_share_endpoint_404_over_tunnel(client, drop_home, tmp_path):
    _mk(drop_home, tmp_path, "s3")
    assert client.get("/_share/s3", headers=_TUNNEL_HDR).status_code == 404


def test_share_unknown_page_404(client, drop_home):
    assert client.get("/_share/nope").status_code == 404


def test_share_requires_index_password_when_set(client, drop_home, tmp_path):
    # When an index password gates the dashboard, /_share (reveal/mutate/delete)
    # must honor it too — a tailnet peer without it can't manage pages.
    _mk(drop_home, tmp_path, "sx", password_hash=auth.hash_password("pw"), password="pw")
    h = auth.hash_password("idxpw")
    (Path(drop_home) / "index.hash").write_text(h)
    assert client.get("/_share/sx").status_code == 404          # no index cookie
    client.set_cookie("drop_index_auth", auth.sign_cookie("index", h))
    r = client.get("/_share/sx")
    assert r.status_code == 200 and r.json["password"] == "pw"   # with it, full access


# ---- POST mutations (Task 4) ----

def _set_tunnel(drop_home, url="https://ext.example.com"):
    import json
    (Path(drop_home) / "tunnel.json").write_text(json.dumps({"url": url}))


def _post(client, pid, action, hdr=None):
    return client.post(f"/_share/{pid}", json={"action": action}, headers=hdr or {})


def test_publish_password(client, drop_home, tmp_path):
    _mk(drop_home, tmp_path, "p1")
    _set_tunnel(drop_home)
    j = _post(client, "p1", "publish_password").json
    assert j["state"] == "B" and j["password"] and j["external_url"].startswith("https://ext")
    # page is now reachable over the tunnel (behind the password → 401, not 404)
    assert client.get("/p/p1/", headers=_TUNNEL_HDR).status_code == 401


def test_publish_public(client, drop_home, tmp_path):
    _mk(drop_home, tmp_path, "p2")
    _set_tunnel(drop_home)
    j = _post(client, "p2", "publish_public").json
    assert j["state"] == "C"
    assert client.get("/p/p2/", headers=_TUNNEL_HDR).status_code == 200


def test_rotate_password(client, drop_home, tmp_path):
    _mk(drop_home, tmp_path, "p3", password_hash=auth.hash_password("old"), password="old")
    _set_tunnel(drop_home)
    j = _post(client, "p3", "rotate_password").json
    assert j["state"] == "B" and j["password"] and j["password"] != "old"


def test_make_public_clears_password(client, drop_home, tmp_path):
    _mk(drop_home, tmp_path, "p4", password_hash=auth.hash_password("x"), password="x")
    _set_tunnel(drop_home)
    j = _post(client, "p4", "make_public").json
    assert j["state"] == "C"
    assert storage.get_page("p4").password_hash == "" and storage.get_page("p4").password == ""


def test_enable_password_from_public(client, drop_home, tmp_path):
    _mk(drop_home, tmp_path, "p5", is_public=True)
    _set_tunnel(drop_home)
    j = _post(client, "p5", "enable_password").json
    assert j["state"] == "B" and j["password"]


def test_unshare_returns_to_tailnet(client, drop_home, tmp_path):
    _mk(drop_home, tmp_path, "p6", password_hash=auth.hash_password("x"), password="x")
    j = _post(client, "p6", "unshare").json
    assert j["state"] == "A"
    assert client.get("/p/p6/", headers=_TUNNEL_HDR).status_code == 404


def test_publish_without_tunnel_503_no_mutation(client, drop_home, tmp_path, monkeypatch):
    _mk(drop_home, tmp_path, "p7")
    # Simulate "no tunnel can be made available" (don't spawn a real cloudflared).
    monkeypatch.setattr(server, "_ensure_tunnel", lambda: None)
    r = _post(client, "p7", "publish_password")
    assert r.status_code == 503
    # state unchanged: still tailnet-only (404 over tunnel)
    assert storage.get_page("p7").password_hash == ""
    assert client.get("/p/p7/", headers=_TUNNEL_HDR).status_code == 404


def test_share_post_404_over_tunnel(client, drop_home, tmp_path):
    _mk(drop_home, tmp_path, "p8")
    assert _post(client, "p8", "publish_public", hdr=_TUNNEL_HDR).status_code == 404


# ---- delete action (Task 5) ----

def test_delete_removes_page(client, drop_home, tmp_path):
    _mk(drop_home, tmp_path, "d1")
    r = _post(client, "d1", "delete")
    assert r.status_code == 200 and r.json.get("deleted") is True
    assert client.get("/_share/d1").status_code == 404
    assert client.get("/p/d1/").status_code == 404


def test_delete_404_over_tunnel_keeps_page(client, drop_home, tmp_path):
    _mk(drop_home, tmp_path, "d2")
    assert _post(client, "d2", "delete", hdr=_TUNNEL_HDR).status_code == 404
    assert storage.get_page("d2") is not None


# ---- managed named tunnel (drop.powrd.cc): external_url uses the domain,
#      gate unchanged (tailnet-only pages still 404 over the tunnel) ----

def test_managed_tunnel_external_url_uses_domain(client, drop_home, tmp_path):
    _mk(drop_home, tmp_path, "m1")
    (drop_home / "managed_tunnel").write_text("https://drop.powrd.cc\n")
    j = _post(client, "m1", "publish_public").json
    assert j["state"] == "C"
    assert j["external_url"] == "https://drop.powrd.cc/p/m1/"
    assert client.get("/p/m1/", headers=_TUNNEL_HDR).status_code == 200


def test_managed_tunnel_tailnet_page_still_404_over_tunnel(client, drop_home, tmp_path):
    _mk(drop_home, tmp_path, "m2")  # not public, no password → tailnet-only
    (drop_home / "managed_tunnel").write_text("https://drop.powrd.cc\n")
    assert client.get("/p/m2/", headers=_TUNNEL_HDR).status_code == 404
