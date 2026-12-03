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
