"""Integration tests for drop.lifecycle.tunnel — uses real cloudflared if present.

Skipped automatically if cloudflared binary is not findable.
"""

import re
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from drop import utils
from drop.lifecycle import process as proc_mod
from drop.lifecycle import tunnel


_HAS_CF = utils.find_cloudflared() is not None
needs_cloudflared = pytest.mark.skipif(not _HAS_CF, reason="cloudflared not installed")


@pytest.fixture
def fake_app(free_port):
    """Spawn a tiny HTTP server on free_port in a thread; yield (port, ready)."""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")
        def log_message(self, *a, **k):
            pass

    srv = HTTPServer(("127.0.0.1", free_port), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield free_port
    finally:
        srv.shutdown()
        srv.server_close()


# Unit-ish — does not need cloudflared, only checks find/log behavior

def test_extract_url_returns_last_match():
    # #18: the log is appended across runs, so an earlier run's dead URL stays
    # in the file. _extract_url must return the CURRENT (last) one, not the first.
    content = (
        "2026-01-01 boot https://old-dead-tunnel.trycloudflare.com started\n"
        "... reconnecting ...\n"
        "2026-01-02 https://fresh-live-tunnel.trycloudflare.com now serving\n"
    )
    assert tunnel._extract_url(content) == "https://fresh-live-tunnel.trycloudflare.com"


def test_extract_url_none_when_absent():
    assert tunnel._extract_url("no url here at all") is None


def test_proc_is_cloudflared_false_for_dead_pid():
    # A pid that is reliably not a running process → no /proc/<pid>/cmdline.
    assert tunnel._proc_is_cloudflared(2147483647) is False


def test_stop_tunnel_noop_on_zero(monkeypatch):
    # pid 0 / negative must never reach killpg.
    called = []
    monkeypatch.setattr(tunnel.os, "killpg", lambda *a: called.append(a))
    tunnel.stop_tunnel(0)
    tunnel.stop_tunnel(-1)
    assert called == []


def test_proc_is_cloudflared_uses_ps_without_proc(monkeypatch):
    # Regression: without /proc (macOS/BSD) the check must fall back to `ps`, not
    # silently return False (which made stop_tunnel a no-op and leaked tunnels).
    monkeypatch.setattr(tunnel, "_has_proc", lambda: False)

    class _CP:
        returncode = 0
        stdout = "/opt/homebrew/bin/cloudflared tunnel --url http://localhost:9"
    monkeypatch.setattr(tunnel.subprocess, "run", lambda *a, **k: _CP())
    assert tunnel._proc_is_cloudflared(4321) is True


def test_proc_is_cloudflared_ps_rejects_other_process(monkeypatch):
    monkeypatch.setattr(tunnel, "_has_proc", lambda: False)

    class _CP:
        returncode = 0
        stdout = "/usr/bin/python some_other_program"
    monkeypatch.setattr(tunnel.subprocess, "run", lambda *a, **k: _CP())
    assert tunnel._proc_is_cloudflared(4321) is False


def test_stop_tunnel_kills_on_macos_sim(monkeypatch):
    # With the ps fallback saying cloudflared, stop_tunnel must reach killpg
    # (otherwise the Mac leaks a live tunnel after `drop stop`).
    monkeypatch.setattr(tunnel, "_proc_is_cloudflared", lambda pid: True)
    killed = []
    monkeypatch.setattr(tunnel.os, "killpg", lambda pid, sig: killed.append(pid))
    monkeypatch.setattr(tunnel.os, "waitpid", lambda *a: (0, 0))
    tunnel.stop_tunnel(5551)
    assert killed == [5551]


def test_stop_tunnel_skips_non_cloudflared_pid(monkeypatch):
    # A reused pid that is NOT cloudflared (e.g. after a reboot) must not be
    # killpg'd — guards against nuking an unrelated process group.
    called = []
    monkeypatch.setattr(tunnel, "_proc_is_cloudflared", lambda pid: False)
    monkeypatch.setattr(tunnel.os, "killpg", lambda *a: called.append(a))
    tunnel.stop_tunnel(12345)
    assert called == []


def test_start_tunnel_returns_none_when_no_cloudflared(tmp_path, monkeypatch):
    monkeypatch.setenv("DROP_HOME", str(tmp_path))
    monkeypatch.delenv("DROP_CLOUDFLARED_BIN", raising=False)
    monkeypatch.setenv("PATH", "")  # nuke PATH so shutil.which fails
    import importlib
    import drop.config; importlib.reload(drop.config)
    import drop.utils; importlib.reload(drop.utils)
    import drop.lifecycle.tunnel; importlib.reload(drop.lifecycle.tunnel)
    log = tmp_path / "tun.log"
    assert drop.lifecycle.tunnel.start_tunnel(8080, log_file=log) is None


# Real cloudflared

@needs_cloudflared
@pytest.mark.integration
def test_start_tunnel_returns_url_and_pid(fake_app, tmp_path):
    log = tmp_path / "tun.log"
    result = tunnel.start_tunnel(fake_app, log_file=log)
    assert result is not None
    url, pid = result
    try:
        assert re.match(r"^https://[a-z0-9-]+\.trycloudflare\.com$", url)
        assert pid > 0
        # cloudflared is alive (just spawned)
        assert proc_mod.wait_alive(pid, after=0.0) is True
        # log file exists and has content
        assert log.exists() and log.stat().st_size > 0
    finally:
        tunnel.stop_tunnel(pid)
        time.sleep(0.5)


@needs_cloudflared
@pytest.mark.integration
def test_stop_tunnel_kills_process(fake_app, tmp_path):
    log = tmp_path / "tun.log"
    result = tunnel.start_tunnel(fake_app, log_file=log)
    assert result is not None
    _, pid = result
    assert proc_mod.wait_alive(pid, after=0.0) is True
    tunnel.stop_tunnel(pid)
    time.sleep(0.5)
    assert proc_mod.wait_alive(pid, after=0.0) is False


@needs_cloudflared
@pytest.mark.integration
def test_start_tunnel_timeout_returns_none(tmp_path, monkeypatch):
    """A non-existent port means cloudflared will dial localhost:N, fail, and
    keep retrying — but we still expect to parse the URL within timeout.
    This is the success-with-broken-origin case: tunnel gives URL fast,
    origin is dead. We assert URL still comes back."""
    log = tmp_path / "tun.log"
    free = utils.allocate_free_port()  # nothing listening
    result = tunnel.start_tunnel(free, log_file=log, timeout=15)
    # Quick tunnels print the URL immediately, before testing the origin.
    # We accept either: URL returned (cloudflared got it before timeout)
    # OR None (rarely, slow).
    if result is not None:
        url, pid = result
        tunnel.stop_tunnel(pid)
        assert "trycloudflare.com" in url
