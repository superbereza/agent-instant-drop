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
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .. import config, utils
from . import cf_dns
from .. import magic

LAUNCHD_LABEL = "cc.powrd.drop-tunnel"
SYSTEMD_UNIT = "drop-tunnel.service"
DEFAULT_ZONE = "powrd.cc"


def _drop_home() -> Path:
    return Path(os.environ.get("DROP_HOME") or Path.home() / ".drop")


def _cf_dir() -> Path:
    return Path.home() / ".cloudflared"


def _cert_path() -> Path:
    return _cf_dir() / "cert.pem"


def _platform() -> str:
    return sys.platform


def _platform_service() -> str:
    return "launchd" if _platform() == "darwin" else "systemd"


def _systemd_unit_path() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / SYSTEMD_UNIT


def _launchd_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"


def _run(args, check: bool = False):
    """Single subprocess chokepoint (mocked in tests)."""
    return subprocess.run(list(args), capture_output=True, text=True,
                          check=check, timeout=60)


def _server_port() -> int:
    pf = _drop_home() / "port"
    if pf.exists():
        try:
            return int(pf.read_text().strip())
        except (OSError, ValueError):
            pass
    try:
        return int(os.environ.get("DROP_PORT", "") or config.DEFAULT_SERVER_PORT)
    except ValueError:
        return config.DEFAULT_SERVER_PORT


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


# --------------------------------------------------------------- cloudflared ops

def _list_tunnel_names(cf: str) -> set:
    """Existing tunnel names, so a generated magic name never clashes."""
    cp = _run([cf, "tunnel", "list", "--output", "json"])
    if cp.returncode != 0:
        return set()
    try:
        return {t.get("name", "") for t in json.loads(cp.stdout) if t.get("name")}
    except (json.JSONDecodeError, TypeError):
        return set()


def _parse_create(stdout: str) -> tuple[str, str]:
    """(uuid, credentials-file-path) from `cloudflared tunnel create` output."""
    uuid = ""
    m = re.search(r"with id ([0-9a-fA-F-]{36})", stdout)
    if m:
        uuid = m.group(1)
    creds = ""
    m = re.search(r"written to (\S+\.json)", stdout)
    if m:
        creds = m.group(1).rstrip(".")
    return uuid, creds


def _tunnel_uuid(cf: str, name: str) -> str:
    cp = _run([cf, "tunnel", "list", "--output", "json"])
    try:
        for t in json.loads(cp.stdout):
            if t.get("name") == name:
                return t.get("id", "")
    except (json.JSONDecodeError, TypeError):
        pass
    return ""


# --------------------------------------------------------------- service manage

def install_service(name: str, config_path: str) -> None:
    cf = utils.find_cloudflared() or "cloudflared"
    if _platform() == "darwin":
        plist = _launchd_plist_path()
        plist.parent.mkdir(parents=True, exist_ok=True)
        utils.atomic_write_text(plist, launchd_plist(LAUNCHD_LABEL, name, config_path, cf))
        uid = os.getuid()
        _run(["launchctl", "bootout", f"gui/{uid}/{LAUNCHD_LABEL}"])
        _run(["launchctl", "bootstrap", f"gui/{uid}", str(plist)])
        _run(["launchctl", "enable", f"gui/{uid}/{LAUNCHD_LABEL}"])
    else:
        unit = _systemd_unit_path()
        unit.parent.mkdir(parents=True, exist_ok=True)
        utils.atomic_write_text(unit, systemd_unit(name, config_path, cf))
        _run(["systemctl", "--user", "daemon-reload"])
        _run(["systemctl", "--user", "enable", "--now", SYSTEMD_UNIT])
        _run(["loginctl", "enable-linger"])


def remove_service() -> None:
    if _platform() == "darwin":
        uid = os.getuid()
        _run(["launchctl", "bootout", f"gui/{uid}/{LAUNCHD_LABEL}"])
        try:
            _launchd_plist_path().unlink()
        except OSError:
            pass
    else:
        _run(["systemctl", "--user", "disable", "--now", SYSTEMD_UNIT])
        try:
            _systemd_unit_path().unlink()
        except OSError:
            pass
        _run(["systemctl", "--user", "daemon-reload"])


# ------------------------------------------------------------------ orchestration

@dataclass
class Result:
    fqdn: str | None = None
    name: str | None = None
    steps: list = field(default_factory=list)
    error: str | None = None
    hint: str | None = None


def claim(name: str | None = None, zone: str = DEFAULT_ZONE,
          port: int | None = None) -> Result:
    r = Result(name=name)
    cf = utils.find_cloudflared()
    if not cf:
        r.error = "cloudflared not found"
        r.hint = "run drop-install-env"
        return r
    cert = _cert_path()
    if not cert.exists():
        r.error = f"no Cloudflare zone cert at {cert}"
        r.hint = f"cloudflared tunnel login   (authorize the {zone} zone once)"
        return r

    if name is None:
        st = read_state()
        name = st["name"] if (st and st.get("name")) else \
            magic.generate_name(_list_tunnel_names(cf))
    else:
        st = read_state()
        if st and st.get("name") and st["name"] != name:
            release()
    r.name = name
    fqdn = f"{name}.{zone}"
    if port is None:
        port = _server_port()

    taken = _list_tunnel_names(cf)
    if name in taken:
        uuid = _tunnel_uuid(cf, name)
        creds = str(_cf_dir() / f"{uuid}.json")
    else:
        cp = _run([cf, "tunnel", "create", name])
        if cp.returncode != 0:
            r.error = f"tunnel create failed: {(cp.stderr or cp.stdout).strip()}"
            return r
        uuid, creds = _parse_create(cp.stdout)
        if not uuid:
            r.error = "could not parse tunnel id from cloudflared output"
            return r
    r.steps.append(f"tunnel {name} ({uuid})")

    cp = _run([cf, "tunnel", "route", "dns", name, fqdn])
    if cp.returncode != 0 and "already exists" not in (cp.stderr + cp.stdout).lower():
        r.error = f"route dns failed: {(cp.stderr or cp.stdout).strip()}"
        return r
    r.steps.append(f"dns {fqdn}")

    cfg_path = _cf_dir() / f"{name}.yml"
    utils.atomic_write_text(cfg_path, ingress_config(name, creds, fqdn, port))
    install_service(name, str(cfg_path))
    r.steps.append("service")

    utils.atomic_write_text(_drop_home() / "managed_tunnel", f"https://{fqdn}\n")
    write_state({"name": name, "uuid": uuid, "fqdn": fqdn, "zone": zone,
                 "port": port, "service": _platform_service()})
    r.fqdn = fqdn
    return r


def release() -> Result:
    r = Result()
    st = read_state()
    if not st:
        # No claim on record: don't tear down a drop-tunnel.service / pin the
        # owner may have configured by hand — only `claim` state authorizes it.
        r.steps.append("no managed-tunnel claim to release — nothing removed")
        return r
    remove_service()
    r.steps.append("service removed")
    name, fqdn, zone = st.get("name"), st.get("fqdn"), st.get("zone")
    r.name, r.fqdn = name, fqdn
    try:
        cert = _cert_path()
        if cert.exists() and fqdn and zone:
            z, tok = cf_dns.credentials(cert)
            cf_dns.delete_cname(fqdn, z, tok)
            r.steps.append(f"dns {fqdn} removed")
    except Exception as e:  # best-effort; never block the rest
        r.steps.append(f"dns delete skipped: {e}")
    cf = utils.find_cloudflared()
    if cf and name:
        cp = _run([cf, "tunnel", "delete", name])
        if getattr(cp, "returncode", 1) == 0:
            r.steps.append(f"tunnel {name} deleted")
        else:
            r.steps.append(f"tunnel {name} delete failed (rc "
                           f"{getattr(cp, 'returncode', '?')})")
    if name:
        try:
            (_cf_dir() / f"{name}.yml").unlink()
        except OSError:
            pass
    try:
        (_drop_home() / "managed_tunnel").unlink()
    except OSError:
        pass
    clear_state()
    r.steps.append("pin cleared")
    return r
