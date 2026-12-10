"""Cloudflared tunnel subprocess management via --logfile (no PIPE).

Why --logfile and not subprocess.PIPE: cloudflared writes ~64KB of stderr
within the first minute. If we capture via PIPE without draining, the
kernel buffer fills, the child blocks on write(), and the tunnel
freezes (CF error 1033/530). Using --logfile (which cloudflared owns)
makes the bug architecturally impossible.
"""

import os
import re
import signal
import subprocess
import time
from pathlib import Path

from ..utils import find_cloudflared
from .process import kill_pg, spawn_managed


_URL_PATTERN = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def _extract_url(content: str) -> str | None:
    """The CURRENT tunnel URL from a cloudflared log: the LAST match. The log is
    appended across runs, so an earlier `search()` (first match) would return a
    dead URL from a previous start."""
    matches = _URL_PATTERN.findall(content)
    return matches[-1] if matches else None


def _has_proc() -> bool:
    """True on Linux (procfs). macOS/BSD have no /proc — isolated for testing."""
    return Path("/proc").is_dir()


def _proc_is_cloudflared(pid: int) -> bool:
    """True if `pid` is (still) a cloudflared process — guards killpg against a
    reused pid belonging to some unrelated process group after a reboot.

    Cross-platform: /proc on Linux, `ps` on macOS/BSD. Without the `ps` fallback
    this returns False everywhere off Linux, which would make stop_tunnel a
    silent no-op on the Mac and leak a live tunnel after `drop stop`."""
    if _has_proc():
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                return b"cloudflared" in f.read()
        except OSError:
            return False
    try:
        cp = subprocess.run(["ps", "-p", str(pid), "-o", "command="],
                            capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return cp.returncode == 0 and "cloudflared" in cp.stdout


def start_tunnel(port: int, log_file: Path, timeout: float = 30.0) -> tuple[str, int] | None:
    """Spawn cloudflared quick tunnel for localhost:port; return (url, pid) or None.

    Output goes to log_file (cloudflared --logfile + spawn_managed log_file
    redirect — belt-and-braces). The log file is tailed for the
    trycloudflare URL up to timeout seconds.
    """
    cloudflared = find_cloudflared()
    if cloudflared is None:
        return None

    log_file = Path(log_file)
    log_file.parent.mkdir(parents=True, exist_ok=True)
    # Truncate: cloudflared appends to --logfile, so leftover lines from a prior
    # run would otherwise leave a stale trycloudflare URL in the file for us (or
    # a later reader) to pick up. Start each run from an empty log.
    log_file.write_text("")

    proc = spawn_managed(
        [
            cloudflared, "tunnel",
            "--url", f"http://localhost:{port}",
            "--no-autoupdate",
            "--logfile", str(log_file),
        ],
        log_file=log_file,  # also redirect via spawn_managed for safety
    )

    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            # cloudflared exited early — failure
            return None
        try:
            content = log_file.read_text(errors="replace")
        except OSError:
            content = ""
        url = _extract_url(content)
        if url:
            return (url, proc.pid)
        time.sleep(0.2)

    # Timed out
    kill_pg(proc.pid)
    return None


def stop_tunnel(pid: int) -> None:
    """Kill the cloudflared process group and reap the zombie. No-op if pid is 0 or dead.

    cloudflared ignores SIGTERM, so we escalate directly to SIGKILL and
    reap the resulting zombie via waitpid so callers can reliably check
    liveness with os.kill(pid, 0).
    """
    if pid <= 0:
        return
    if not _proc_is_cloudflared(pid):
        return  # pid reused by an unrelated process (e.g. after a reboot)
    try:
        os.killpg(pid, signal.SIGKILL)
    except OSError:
        return
    # Reap the zombie so os.kill(pid, 0) no longer sees it as alive.
    try:
        os.waitpid(pid, 0)
    except ChildProcessError:
        # Not our child (spawned detached) — nothing to reap from this process.
        pass
    except OSError:
        pass
