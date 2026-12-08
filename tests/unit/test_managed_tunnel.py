"""Unit tests for the managed named-tunnel marker (~/.drop/managed_tunnel).

The marker's presence means a stable external named Cloudflare tunnel
(e.g. drop.powrd.cc) is managed OUTSIDE drop: its URL is the authoritative
external base, and drop must not spawn/rotate a quick tunnel.
"""

from types import SimpleNamespace

from drop import cli, server, utils

QUICK = "https://armor-appeared.trycloudflare.com"
DOMAIN = "https://drop.powrd.cc"


def test_managed_tunnel_url_absent(drop_home):
    assert utils.managed_tunnel_url() is None


def test_managed_tunnel_url_present(drop_home):
    (drop_home / "managed_tunnel").write_text("https://drop.powrd.cc\n")
    assert utils.managed_tunnel_url() == "https://drop.powrd.cc"


def test_managed_tunnel_url_blank_is_none(drop_home):
    (drop_home / "managed_tunnel").write_text("   \n")
    assert utils.managed_tunnel_url() is None


def test_managed_tunnel_url_strips_trailing_slash(drop_home):
    (drop_home / "managed_tunnel").write_text("https://drop.powrd.cc/\n")
    assert utils.managed_tunnel_url() == "https://drop.powrd.cc"


# ---- external base resolvers prefer the managed URL over the quick tunnel ----

def test_cli_external_base_prefers_managed(drop_home):
    (drop_home / "tunnel.json").write_text('{"url": "%s", "pid": 1}' % QUICK)
    (drop_home / "managed_tunnel").write_text(DOMAIN + "\n")
    assert cli._external_base_url() == DOMAIN


def test_server_external_base_prefers_managed(drop_home):
    (drop_home / "tunnel.json").write_text('{"url": "%s"}' % QUICK)
    (drop_home / "managed_tunnel").write_text(DOMAIN + "\n")
    assert server._external_base() == DOMAIN


def test_cli_external_base_falls_back_to_quick_without_managed(drop_home):
    (drop_home / "tunnel.json").write_text('{"url": "%s", "pid": 1}' % QUICK)
    assert cli._external_base_url() == QUICK


def test_server_external_base_falls_back_to_quick_without_managed(drop_home):
    (drop_home / "tunnel.json").write_text('{"url": "%s"}' % QUICK)
    assert server._external_base() == QUICK


def test_static_tailnet_base_unchanged_by_managed(drop_home, monkeypatch):
    # The dashboard/tailnet base must NOT be hijacked by the managed external URL.
    # _static_base_url reads config.PUBLIC_URL_FILE (frozen to the real ~/.drop at
    # import), so point it at the isolated home for a deterministic result.
    tailnet = "https://dev-server-ufo-india.taildc03f0.ts.net:9443"
    monkeypatch.setattr(cli.config, "PUBLIC_URL_FILE", drop_home / "base_url")
    (drop_home / "base_url").write_text(tailnet + "\n")
    (drop_home / "managed_tunnel").write_text(DOMAIN + "\n")
    result = cli._static_base_url()
    assert result[0] == tailnet


# ---- start_server does not spawn a quick tunnel when managed ----

def _stub_start_server(monkeypatch):
    """Make the PID-fallback start_server path reach the tunnel branch cheaply.
    Returns the `spawned` list a monkeypatched start_tunnel appends to."""
    from drop.lifecycle import server as lc
    monkeypatch.setattr(lc, "has_systemd", lambda: False)
    monkeypatch.setattr(lc, "is_behind_nat", lambda: True)
    monkeypatch.setattr(lc, "find_cloudflared", lambda: "/usr/bin/cloudflared")
    monkeypatch.setattr(lc, "_load_pid", lambda: 0)
    monkeypatch.setattr(lc, "_save_pid", lambda pid: None)
    monkeypatch.setattr(lc.proc, "spawn_managed",
                        lambda *a, **k: SimpleNamespace(pid=424242))
    monkeypatch.setattr(lc.utils, "wait_for_port", lambda *a, **k: True)
    spawned = []
    monkeypatch.setattr(lc.tunnel_mod, "start_tunnel",
                        lambda *a, **k: (spawned.append(1), ("https://x.trycloudflare.com", 1))[1])
    return lc, spawned


def test_start_server_skips_quick_tunnel_when_managed(drop_home, monkeypatch, free_port):
    lc, spawned = _stub_start_server(monkeypatch)
    (drop_home / "managed_tunnel").write_text(DOMAIN + "\n")
    lc.start_server(port=free_port, host="127.0.0.1", no_tunnel=False)
    assert spawned == []


def test_start_server_spawns_quick_tunnel_without_managed(drop_home, monkeypatch, free_port):
    # Control: same path, no managed marker → the quick tunnel IS spawned
    # (proves the test exercises the real tunnel branch).
    lc, spawned = _stub_start_server(monkeypatch)
    lc.start_server(port=free_port, host="127.0.0.1", no_tunnel=False)
    assert spawned == [1]


# ---- cmd_tunnel cooperates with a managed tunnel ----

def test_cmd_tunnel_ensure_managed_probes_only(drop_home, monkeypatch, capsys):
    (drop_home / "managed_tunnel").write_text(DOMAIN + "\n")
    monkeypatch.setattr(cli, "_probe_url", lambda u: (True, "200"))
    from drop.lifecycle import tunnel as t
    spawned = []
    monkeypatch.setattr(t, "start_tunnel",
                        lambda *a, **k: (spawned.append(1), ("x", 1))[1])
    rc = cli.cmd_tunnel(SimpleNamespace(action="ensure"))
    assert rc == 0
    assert spawned == []
    assert DOMAIN in capsys.readouterr().out


def test_cmd_tunnel_restart_managed_refuses(drop_home, monkeypatch, capsys):
    (drop_home / "managed_tunnel").write_text(DOMAIN + "\n")
    from drop.lifecycle import tunnel as t
    spawned = []
    monkeypatch.setattr(t, "start_tunnel",
                        lambda *a, **k: (spawned.append(1), ("x", 1))[1])
    rc = cli.cmd_tunnel(SimpleNamespace(action="restart"))
    assert rc != 0
    assert spawned == []
    err = capsys.readouterr().err
    assert "drop-tunnel" in err or "managed" in err.lower()


# ---- `drop tunnel url` sets / clears / shows the managed URL ----

def test_cmd_tunnel_url_set_then_status(drop_home, capsys):
    rc = cli.cmd_tunnel(SimpleNamespace(action="url", value=DOMAIN, clear=False))
    assert rc == 0
    assert (drop_home / "managed_tunnel").read_text().strip() == DOMAIN
    capsys.readouterr()
    rc = cli.cmd_tunnel(SimpleNamespace(action="url", value=None, clear=False))
    assert rc == 0
    assert DOMAIN in capsys.readouterr().out


def test_cmd_tunnel_url_set_stops_quick_tunnel_and_removes_json(drop_home, monkeypatch):
    (drop_home / "tunnel.json").write_text('{"url": "%s", "pid": 777}' % QUICK)
    from drop.lifecycle import tunnel as t
    stopped = []
    monkeypatch.setattr(t, "stop_tunnel", lambda pid: stopped.append(pid))
    cli.cmd_tunnel(SimpleNamespace(action="url", value=DOMAIN, clear=False))
    assert stopped == [777]
    assert not (drop_home / "tunnel.json").exists()


def test_cmd_tunnel_url_clear(drop_home):
    (drop_home / "managed_tunnel").write_text(DOMAIN + "\n")
    rc = cli.cmd_tunnel(SimpleNamespace(action="url", value=None, clear=True))
    assert rc == 0
    assert not (drop_home / "managed_tunnel").exists()


def test_cmd_tunnel_url_rejects_bare_host(drop_home):
    rc = cli.cmd_tunnel(SimpleNamespace(action="url", value="drop.powrd.cc", clear=False))
    assert rc != 0
    assert not (drop_home / "managed_tunnel").exists()
