"""Unit tests for CLI logic that doesn't need a subprocess: ambiguous-id
resolution (O8) and the degraded app status (O7)."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from drop import cli, runtime, storage, utils


def _dead_pid() -> int:
    """A pid that is reliably not alive."""
    pid = 2147483647
    try:
        os.kill(pid, 0)
        pytest.skip("chosen dead pid happens to be alive")
    except ProcessLookupError:
        return pid
    except PermissionError:
        pytest.skip("cannot probe chosen pid")
    return pid


# O8 — ambiguous identifier

def test_matching_page_ids_disambiguates(drop_home):
    for pid in ("abc111aaaaaaaaaa", "abc222bbbbbbbbbb", "zzz333cccccccccc"):
        storage.add_page(storage.Page(page_id=pid, source=Path("/tmp/x"), type="static"))
    assert set(storage.matching_page_ids("abc")) == {"abc111aaaaaaaaaa", "abc222bbbbbbbbbb"}
    assert storage.matching_page_ids("abc111aaaaaaaaaa") == ["abc111aaaaaaaaaa"]
    assert storage.matching_page_ids("nope") == []


def test_cmd_remove_reports_ambiguous(drop_home, capsys):
    for pid in ("abc111aaaaaaaaaa", "abc222bbbbbbbbbb"):
        storage.add_page(storage.Page(page_id=pid, source=Path("/tmp/x"), type="static"))
    rc = cli.cmd_remove(SimpleNamespace(id="abc"))
    out = capsys.readouterr()
    assert rc == 1
    assert "ambiguous" in out.err.lower()
    # nothing was removed
    assert len(storage.list_pages()) == 2


# O7 — degraded status when the app lives but its proxy died

def test_cmd_list_shows_degraded(drop_home, capsys, monkeypatch):
    monkeypatch.setattr(utils, "detect_ip", lambda *a, **k: "1.2.3.4")
    storage.add_page(storage.Page(
        page_id="app1", source=Path("/tmp/x"), type="app", name="app1",
        port=12345, auth=storage.AuthConfig(scheme="basic", user="drop",
                                            password_hash="sha256:deadbeef"),
    ))
    rt = runtime.PageRuntime(page_id="app1", app_pid=os.getpid(),
                             proxy_pid=_dead_pid(), proxy_port=54321)
    runtime.save_runtime(rt)
    cli.cmd_list(SimpleNamespace(all=True))
    out = capsys.readouterr().out
    assert "degraded" in out.lower() and "proxy" in out.lower()


# ── _probe_url: Cloudflare edge 5xx (530 zombie) must read as DEAD, origin 4xx as ALIVE ──
def test_probe_url_cf_edge_codes(monkeypatch):
    import urllib.request
    import urllib.error
    from drop.cli import _probe_url

    def _raiser(code):
        def _open(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, code, "x", {}, None)
        return _open

    for code, expected_alive in [(530, False), (502, False), (521, False),
                                 (401, True), (404, True), (200, True)]:
        monkeypatch.setattr(urllib.request, "urlopen", _raiser(code))
        alive, detail = _probe_url("https://x.trycloudflare.com")
        assert alive is expected_alive, f"HTTP {code} → alive={alive}, want {expected_alive}"
        assert str(code) in detail


# drop unfurl — UA tally view

def test_cmd_unfurl_empty(drop_home, capsys):
    assert cli.cmd_unfurl(SimpleNamespace(reset=False)) == 0
    assert "No user-agents recorded" in capsys.readouterr().out


def test_cmd_unfurl_table_sorted_by_count(drop_home, capsys):
    from drop import unfurl
    long_ua = "Mozilla/5.0 " + "z" * 200
    unfurl.record_ua(long_ua, False)
    for _ in range(3):
        unfurl.record_ua("TelegramBot (like TwitterBot)", True)
    assert cli.cmd_unfurl(SimpleNamespace(reset=False)) == 0
    out = capsys.readouterr().out
    lines = [l for l in out.splitlines() if "TelegramBot" in l or "Mozilla" in l]
    assert "TelegramBot" in lines[0] and "yes" in lines[0] and " 3 " in f" {lines[0]} "
    assert "Mozilla" in lines[1] and "no" in lines[1]
    assert "z" * 200 not in out and "…" in lines[1]


def test_cmd_unfurl_reset(drop_home, capsys):
    from drop import unfurl
    unfurl.record_ua("TelegramBot", True)
    assert cli.cmd_unfurl(SimpleNamespace(reset=True)) == 0
    assert unfurl.load_tally() == {}
    assert "cleared" in capsys.readouterr().out.lower()


# --- Security hardening #6, #17 (publish safety) ---

def _add_args(path, **over):
    d = dict(path=str(path), run=None, port=None, auth=None, public=False,
             password=None, external=False, rewrite_host=False,
             allow_side_door=False, new=False, base_url=None, allow_tmp=True,
             name=None, desc=None, back_bar=True)
    d.update(over)
    return SimpleNamespace(**d)


def test_empty_password_is_rejected(drop_home, tmp_path):
    # #6: `--password ""` must error, not silently publish a state-B page whose
    # blank password passes over the tunnel while the CLI says "tailnet-only".
    f = tmp_path / "notes.html"
    f.write_text("x")
    assert cli.cmd_add(_add_args(f, password="")) != 0
    assert storage.load_pages() == {}            # nothing published


def test_republish_asking_external_on_tailnet_page_errors(drop_home, tmp_path):
    # #17: re-adding the same source with --external must NOT hand back the
    # existing tailnet-only link (404 over the tunnel). It errors and points at
    # `drop update` / `--new`.
    f = tmp_path / "r.html"
    f.write_text("x")
    assert cli.cmd_add(_add_args(f)) == 0                       # tailnet-only
    assert cli.cmd_add(_add_args(f, external=True)) != 0        # mismatch → error


# --- Security hardening Group F (lifecycle correctness) ---

def test_cmd_remove_stops_running_app_first(drop_home, monkeypatch, capsys):
    # #7: removing an app page must stop the app (process + proxy + tunnel)
    # before deleting the record, or they orphan with the tunnel URL still live.
    storage.add_page(storage.Page(
        page_id="app9", source=Path("/tmp/x"), type="app", name="app9", port=7777,
    ))
    stopped = []
    monkeypatch.setattr(cli.app_lifecycle, "stop_app", lambda page: stopped.append(page.page_id))
    rc = cli.cmd_remove(SimpleNamespace(id="app9"))
    assert rc == 0
    assert stopped == ["app9"]
    assert storage.load_pages() == {}


def test_cmd_remove_static_page_does_not_call_stop_app(drop_home, monkeypatch):
    # A static page has no app to stop — stop_app must not be invoked.
    storage.add_page(storage.Page(page_id="st9", source=Path("/tmp/x"), type="static"))
    called = []
    monkeypatch.setattr(cli.app_lifecycle, "stop_app", lambda page: called.append(page.page_id))
    assert cli.cmd_remove(SimpleNamespace(id="st9")) == 0
    assert called == []


def test_cmd_start_reuses_configured_port(drop_home, monkeypatch):
    # #9: `drop start` with no --port reuses the configured port, not the default.
    (drop_home / "systemd.env").write_text("DROP_PORT=8090\n")
    seen = {}
    monkeypatch.setattr(cli.utils, "detect_ip", lambda *a, **k: "1.2.3.4")
    monkeypatch.setattr(cli.server_lifecycle, "start_server",
                        lambda **kw: seen.update(kw) or SimpleNamespace(error=None, url="http://x/"))
    rc = cli.cmd_start(SimpleNamespace(name=None, port=None, host=None, no_tunnel=True))
    assert rc == 0
    assert seen["port"] == 8090


def test_cmd_start_explicit_port_wins(drop_home, monkeypatch):
    (drop_home / "systemd.env").write_text("DROP_PORT=8090\n")
    seen = {}
    monkeypatch.setattr(cli.utils, "detect_ip", lambda *a, **k: "1.2.3.4")
    monkeypatch.setattr(cli.server_lifecycle, "start_server",
                        lambda **kw: seen.update(kw) or SimpleNamespace(error=None, url="http://x/"))
    assert cli.cmd_start(SimpleNamespace(name=None, port=9191, host=None, no_tunnel=True)) == 0
    assert seen["port"] == 9191


def test_cmd_start_prints_real_bound_host_not_detect_ip(drop_home, monkeypatch, capsys):
    # #24: the server binds loopback; `drop start` must print 127.0.0.1, not a
    # guessed detect_ip() LAN address that nothing listens on.
    monkeypatch.delenv("DROP_HOST", raising=False)
    monkeypatch.setattr(cli.utils, "detect_ip", lambda *a, **k: "192.168.1.50")
    seen = {}
    monkeypatch.setattr(cli.server_lifecycle, "start_server",
                        lambda **kw: seen.update(kw)
                        or SimpleNamespace(error=None, url=f"http://{kw['host']}:{kw['port']}/"))
    assert cli.cmd_start(SimpleNamespace(name=None, port=8090, host=None, no_tunnel=True)) == 0
    assert seen["host"] == "127.0.0.1"
    assert "127.0.0.1:8090" in capsys.readouterr().out
    assert "192.168.1.50" not in seen["host"]
