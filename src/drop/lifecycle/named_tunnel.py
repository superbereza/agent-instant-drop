"""Stand up / tear down a per-machine managed named Cloudflare tunnel.

`drop tunnel claim` picks a magic ``<adjective>-drop`` label, creates a named
tunnel, routes ``<label>.<zone>`` DNS to it, installs an always-on service
(systemd --user on Linux, launchd LaunchAgent on macOS), and pins it as the
managed external base. `drop tunnel release` reverses it all (incl. the DNS
CNAME) so nothing dangling is left behind.

This module holds the pure builders + state; the orchestration (claim/release)
lives alongside and shells out to cloudflared + the platform service manager.
"""

import json
import os
from pathlib import Path

from .. import utils

LAUNCHD_LABEL = "cc.powrd.drop-tunnel"
SYSTEMD_UNIT = "drop-tunnel.service"


def _drop_home() -> Path:
    return Path(os.environ.get("DROP_HOME") or Path.home() / ".drop")


# ---------------------------------------------------------------- pure builders

def ingress_config(name: str, creds_path: str, fqdn: str, port: int) -> str:
    """cloudflared ingress config for this tunnel (own file, not a shared one)."""
    return (
        f"tunnel: {name}\n"
        f"credentials-file: {creds_path}\n"
        "ingress:\n"
        f"  - hostname: {fqdn}\n"
        f"    service: http://127.0.0.1:{port}\n"
        "  - service: http_status:404\n"
    )


def systemd_unit(name: str, config_path: str, cloudflared: str) -> str:
    return (
        "[Unit]\n"
        f"Description=drop named Cloudflare tunnel ({name})\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n\n"
        "[Service]\n"
        f"ExecStart={cloudflared} tunnel --config {config_path} "
        f"--no-autoupdate run {name}\n"
        "Restart=on-failure\n"
        "RestartSec=5\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def launchd_plist(label: str, name: str, config_path: str, cloudflared: str) -> str:
    log = _drop_home() / "logs" / "drop-tunnel.log"
    args = [cloudflared, "tunnel", "--config", config_path,
            "--no-autoupdate", "run", name]
    arg_xml = "\n".join(f"        <string>{a}</string>" for a in args)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0">\n'
        "<dict>\n"
        f"    <key>Label</key>\n    <string>{label}</string>\n"
        "    <key>ProgramArguments</key>\n    <array>\n"
        f"{arg_xml}\n    </array>\n"
        "    <key>RunAtLoad</key>\n    <true/>\n"
        "    <key>KeepAlive</key>\n    <true/>\n"
        f"    <key>StandardOutPath</key>\n    <string>{log}</string>\n"
        f"    <key>StandardErrorPath</key>\n    <string>{log}</string>\n"
        "</dict>\n</plist>\n"
    )


# ------------------------------------------------------------------------ state

def _state_file() -> Path:
    return _drop_home() / "tunnel_claim.json"


def read_state() -> dict | None:
    try:
        return json.loads(_state_file().read_text())
    except (OSError, json.JSONDecodeError):
        return None


def write_state(state: dict) -> None:
    utils.atomic_write_text(_state_file(), json.dumps(state, indent=2) + "\n")


def clear_state() -> None:
    try:
        _state_file().unlink()
    except OSError:
        pass
