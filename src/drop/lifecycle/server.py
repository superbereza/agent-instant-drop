"""Atomic drop static-server lifecycle.

Two paths:
  - systemd-managed (Linux with user systemd): uses ~/.drop/systemd.env
    for port, restarts via systemctl
  - PID fallback (macOS, no-systemd): spawn drop.server.run_server via
    spawn_managed, save pid to ~/.drop/server.pid
"""

import os
import signal
import subprocess
import sys
from pathlib import Path

from .. import config, utils
from ..utils import has_systemd, is_behind_nat, find_cloudflared
from . import process as proc, tunnel as tunnel_mod
from .app import StartResult


def _pid_file() -> Path:
    home_env = os.environ.get("DROP_HOME")
    base = Path(home_env) if home_env else Path.home() / ".drop"
    base.mkdir(parents=True, exist_ok=True)
    return base / "server.pid"


def _save_pid(pid: int) -> None:
    _pid_file().write_text(str(pid))


def _load_pid() -> int:
    p = _pid_file()
    if not p.exists():
        return 0
    try:
        return int(p.read_text().strip())
    except (OSError, ValueError):
        return 0


def _clear_pid() -> None:
    p = _pid_file()
    if p.exists():
        p.unlink()


def read_configured_port() -> int | None:
    """The port the server is already configured for (systemd.env DROP_PORT), or
    None. `drop start` with no --port uses this so it never silently resets a
    customized port to the default and breaks the running unit + tunnel (on this
    machine the service is 8090; the default 8080 is a legacy apache)."""
    env_file = _drop_base() / "systemd.env"
    try:
        for line in env_file.read_text().splitlines():
            if line.strip().startswith("DROP_PORT="):
                return int(line.split("=", 1)[1].strip())
    except (OSError, ValueError):
        return None
    return None


def _tunnel_pid_file() -> Path:
    return _drop_base() / "server.tunnel.pid"


def _save_tunnel_pid(pid: int) -> None:
    _tunnel_pid_file().write_text(str(pid))


def _load_tunnel_pid() -> int:
    p = _tunnel_pid_file()
    try:
        return int(p.read_text().strip())
    except (OSError, ValueError):
        return 0


def _drop_base() -> Path:
    base = Path(os.environ.get("DROP_HOME") or Path.home() / ".drop")
    base.mkdir(parents=True, exist_ok=True)
    return base


def _write_server_meta(host: str, port: int, tunnel_url: str | None = None) -> None:
    """Record the server's real bind + tunnel so the CLI can print correct URLs.

    Without this the CLI guesses DEFAULT_SERVER_PORT (8080) and detect_ip(),
    printing an address that does not resolve.
    """
    import json
    base = _drop_base()
    (base / "port").write_text(str(port))
    (base / "host").write_text(host)
    tunnel_file = base / "tunnel.json"
    if tunnel_url:
        tunnel_file.write_text(json.dumps({"url": tunnel_url}))
    elif tunnel_file.exists():
        tunnel_file.unlink()


def start_server(*, port: int, host: str, no_tunnel: bool) -> StartResult:
    """Start the drop static server. Returns StartResult."""
    # Already running?
    existing_pid = _load_pid()
    if existing_pid > 0:
        try:
            os.kill(existing_pid, 0)
            return StartResult(
                url=f"http://{host}:{port}/",
                warnings=["server already running"],
            )
        except OSError:
            _clear_pid()

    if has_systemd():
        env_file = Path(os.environ.get("DROP_HOME") or Path.home() / ".drop") / "systemd.env"
        env_file.parent.mkdir(parents=True, exist_ok=True)
        env_file.write_text(f"DROP_PORT={port}\n")
        # Enable the unit (+ linger) so the server comes back on its own after a
        # reboot — otherwise the tunnel service (which IS enabled) comes up to an
        # origin that isn't there, and every external request 502s. Best-effort:
        # a failure here must not block the start itself.
        for extra in (["systemctl", "--user", "enable", "drop.service"],
                      ["loginctl", "enable-linger"]):
            try:
                subprocess.run(extra, check=False, capture_output=True, timeout=5)
            except (subprocess.SubprocessError, FileNotFoundError):
                pass
        # Restart the unit (or start if not running) so it picks up new env
        try:
            subprocess.run(
                ["systemctl", "--user", "restart", "drop.service"],
                check=True, capture_output=True, timeout=5,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired,
                FileNotFoundError) as e:
            return StartResult(error=f"systemctl failed: {e}",
                               hint="Run drop-install-env to (re)create the drop.service unit.")
        # Wait for port
        if not utils.wait_for_port("127.0.0.1", port, timeout=10):
            return StartResult(error=f"server did not bind {port} after systemd restart")
        _write_server_meta(os.environ.get("DROP_HOST", "127.0.0.1"), port)
        return StartResult(url=f"http://{host}:{port}/",
                            warnings=["systemd-managed (auto-restart on failure)"])

    # PID fallback path
    log_file = (Path(os.environ.get("DROP_HOME") or Path.home() / ".drop")
                / "logs" / "server.log")
    log_file.parent.mkdir(parents=True, exist_ok=True)
    # Spawn drop.server.run_server in a subprocess
    cmd = [
        sys.executable, "-c",
        f"from drop.server import run_server; run_server(port={port})",
    ]
    p = proc.spawn_managed(cmd, log_file=log_file)

    if not utils.wait_for_port("127.0.0.1", port, timeout=5):
        proc.kill_pg(p.pid)
        return StartResult(
            error=f"server did not bind 127.0.0.1:{port} within 5s",
            hint=f"see {log_file}",
        )
    _save_pid(p.pid)

    bind_host = os.environ.get("DROP_HOST", "127.0.0.1")

    # Tunnel (NAT detection only for the static server). A managed named tunnel
    # (~/.drop/managed_tunnel) fronts the server from its own service — never
    # spawn a competing quick tunnel under it.
    if not no_tunnel and not utils.managed_tunnel_url() and is_behind_nat() and find_cloudflared():
        tunnel_log = (Path(os.environ.get("DROP_HOME") or Path.home() / ".drop")
                       / "logs" / "server.tunnel.log")
        result = tunnel_mod.start_tunnel(port, log_file=tunnel_log)
        if result:
            url, tun_pid = result
            _save_tunnel_pid(tun_pid)  # so stop_server can reap it (no orphan)
            _write_server_meta(bind_host, port, tunnel_url=url)
            return StartResult(url=url, warnings=["tunneled via cloudflared"])

    _write_server_meta(bind_host, port)
    return StartResult(url=f"http://{host}:{port}/")


def stop_server() -> None:
    """Stop the drop static server."""
    if has_systemd():
        try:
            subprocess.run(
                ["systemctl", "--user", "stop", "drop.service"],
                check=False, capture_output=True, timeout=5,
            )
        except (subprocess.TimeoutExpired, FileNotFoundError):
            pass
        return
    pid = _load_pid()
    if pid > 0:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    _clear_pid()
    # Reap the quick tunnel too — otherwise cloudflared keeps running and its
    # trycloudflare URL stays live (and leaks) after the server is gone.
    tun_pid = _load_tunnel_pid()
    if tun_pid > 0:
        tunnel_mod.stop_tunnel(tun_pid)
    _tunnel_pid_file().unlink(missing_ok=True)
