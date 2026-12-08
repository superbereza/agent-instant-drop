"""Unit tests for claim()/release() orchestration (cloudflared + service mocked)."""

import base64
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from drop.lifecycle import named_tunnel as nt


def _fake_cert(cfdir):
    body = base64.b64encode(json.dumps(
        {"zoneID": "z" * 32, "apiToken": "tok", "accountID": "a" * 32}
    ).encode()).decode()
    (cfdir / "cert.pem").write_text(
        "-----BEGIN ARGO TUNNEL TOKEN-----\n" + body
        + "\n-----END ARGO TUNNEL TOKEN-----\n")


@pytest.fixture
def cfdir(tmp_path, monkeypatch):
    d = tmp_path / ".cloudflared"
    d.mkdir()
    monkeypatch.setattr(nt, "_cf_dir", lambda: d)
    return d


def _mock_cloudflared(monkeypatch, runs):
    monkeypatch.setattr(nt.utils, "find_cloudflared", lambda: "/usr/bin/cloudflared")

    def fake_run(args, **kw):
        runs.append(list(args))
        if "create" in args:
            out = ("Created tunnel amazing-drop with id 1234abcd-ffff-0000-1111-222233334444\n"
                   "Tunnel credentials written to /cf/1234abcd.json.\n")
            return SimpleNamespace(returncode=0, stdout=out, stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(nt, "_run", fake_run)


def test_claim_missing_cloudflared(drop_home, cfdir, monkeypatch):
    _fake_cert(cfdir)
    monkeypatch.setattr(nt.utils, "find_cloudflared", lambda: None)
    res = nt.claim(name="amazing-drop", zone="powrd.cc", port=8090)
    assert res.error
    assert not (Path(drop_home) / "managed_tunnel").exists()


def test_claim_missing_cert(drop_home, cfdir, monkeypatch):
    # no cert written
    monkeypatch.setattr(nt.utils, "find_cloudflared", lambda: "/usr/bin/cloudflared")
    res = nt.claim(name="amazing-drop", zone="powrd.cc", port=8090)
    assert res.error
    assert "login" in (res.hint or "").lower()
    assert not (Path(drop_home) / "managed_tunnel").exists()


def test_claim_happy_path(drop_home, cfdir, monkeypatch):
    _fake_cert(cfdir)
    runs = []
    _mock_cloudflared(monkeypatch, runs)
    monkeypatch.setattr(nt, "_list_tunnel_names", lambda cf: set())
    installed = []
    monkeypatch.setattr(nt, "install_service", lambda name, cfg: installed.append((name, cfg)))

    res = nt.claim(name="amazing-drop", zone="powrd.cc", port=8090)

    assert res.error is None
    assert res.fqdn == "amazing-drop.powrd.cc"
    assert any("create" in a for a in runs)
    assert any("route" in a and "dns" in a for a in runs)
    # config written for this tunnel
    assert (cfdir / "amazing-drop.yml").exists()
    assert "http://127.0.0.1:8090" in (cfdir / "amazing-drop.yml").read_text()
    # service installed
    assert installed and installed[0][0] == "amazing-drop"
    # pinned + state recorded
    assert (Path(drop_home) / "managed_tunnel").read_text().strip() == "https://amazing-drop.powrd.cc"
    st = nt.read_state()
    assert st["name"] == "amazing-drop" and st["fqdn"] == "amazing-drop.powrd.cc"
    assert st["uuid"].startswith("1234abcd")


def test_claim_auto_magic_name_avoids_taken(drop_home, cfdir, monkeypatch):
    _fake_cert(cfdir)
    runs = []
    _mock_cloudflared(monkeypatch, runs)
    # all but one adjective taken
    from drop import magic
    free = magic.ADJECTIVES[0]
    monkeypatch.setattr(nt, "_list_tunnel_names",
                        lambda cf: {f"{a}-drop" for a in magic.ADJECTIVES[1:]})
    monkeypatch.setattr(nt, "install_service", lambda name, cfg: None)
    res = nt.claim(name=None, zone="powrd.cc", port=8090)
    assert res.fqdn == f"{free}-drop.powrd.cc"


def test_release_full_cleanup(drop_home, cfdir, monkeypatch):
    _fake_cert(cfdir)
    (cfdir / "amazing-drop.yml").write_text("tunnel: amazing-drop\n")
    (Path(drop_home) / "managed_tunnel").write_text("https://amazing-drop.powrd.cc\n")
    nt.write_state({"name": "amazing-drop", "uuid": "u", "fqdn": "amazing-drop.powrd.cc",
                    "zone": "powrd.cc", "port": 8090, "service": "systemd"})
    runs = []
    monkeypatch.setattr(nt.utils, "find_cloudflared", lambda: "/usr/bin/cloudflared")
    monkeypatch.setattr(nt, "_run", lambda args, **kw: runs.append(list(args)) or SimpleNamespace(returncode=0, stdout="", stderr=""))
    removed = []
    monkeypatch.setattr(nt, "remove_service", lambda: removed.append(True))
    dns = []
    monkeypatch.setattr(nt.cf_dns, "delete_cname", lambda fqdn, zone, token: dns.append(fqdn) or True)

    res = nt.release()

    assert res.error is None
    assert removed == [True]
    assert dns == ["amazing-drop.powrd.cc"]
    assert any("delete" in a for a in runs)           # cloudflared tunnel delete
    assert not (cfdir / "amazing-drop.yml").exists()
    assert not (Path(drop_home) / "managed_tunnel").exists()
    assert nt.read_state() is None


def test_release_no_state_is_noop_ok(drop_home, cfdir, monkeypatch):
    monkeypatch.setattr(nt, "remove_service", lambda: None)
    res = nt.release()
    assert res.error is None
