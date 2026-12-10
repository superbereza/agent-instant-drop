"""Unit tests for the named-tunnel pure builders + state file."""

from drop.lifecycle import named_tunnel as nt


def test_ingress_config_content():
    cfg = nt.ingress_config("fabulous-drop",
                            "/home/u/.cloudflared/uuid.json",
                            "fabulous-drop.powrd.cc", 8090)
    assert "tunnel: fabulous-drop" in cfg
    assert "credentials-file: /home/u/.cloudflared/uuid.json" in cfg
    assert "hostname: fabulous-drop.powrd.cc" in cfg
    assert "service: http://127.0.0.1:8090" in cfg
    assert "http_status:404" in cfg


def test_systemd_unit_content():
    u = nt.systemd_unit("fabulous-drop", "/c/fabulous-drop.yml", "/usr/bin/cloudflared")
    assert ("ExecStart=/usr/bin/cloudflared tunnel --config /c/fabulous-drop.yml "
            "--no-autoupdate run fabulous-drop") in u
    assert "WantedBy=default.target" in u


def test_launchd_plist_content():
    p = nt.launchd_plist("cc.powrd.drop-tunnel", "fabulous-drop",
                         "/c/fabulous-drop.yml", "/opt/homebrew/bin/cloudflared")
    assert "cc.powrd.drop-tunnel" in p
    for tok in ("tunnel", "--config", "/c/fabulous-drop.yml", "run", "fabulous-drop"):
        assert f"<string>{tok}</string>" in p
    assert "RunAtLoad" in p and "KeepAlive" in p


def test_state_roundtrip(drop_home):
    st = {"name": "fabulous-drop", "uuid": "u", "fqdn": "fabulous-drop.powrd.cc",
          "zone": "powrd.cc", "port": 8090, "service": "systemd"}
    nt.write_state(st)
    assert nt.read_state() == st


def test_state_absent_is_none(drop_home):
    assert nt.read_state() is None


def test_release_without_claim_removes_nothing(drop_home, monkeypatch):
    # #20: `release` with no claim on record must NOT tear down a
    # drop-tunnel.service / pin the owner set up by hand. It no-ops loudly.
    called = []
    monkeypatch.setattr(nt, "remove_service", lambda: called.append("remove_service"))
    r = nt.release()
    assert called == []
    assert r.error is None
    assert any("nothing removed" in s for s in r.steps)
