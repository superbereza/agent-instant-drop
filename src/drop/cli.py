"""drop CLI — argparse + dispatch + formatting.

All business logic lives in lifecycle/ and storage/runtime modules.
This file translates user input into Page/StartResult and prints output.
"""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from . import config, runtime, storage, utils
from .auth import (generate_auth_creds, generate_password, hash_password)
from .lifecycle import app as app_lifecycle, server as server_lifecycle
from .lifecycle.tunnel import _URL_PATTERN
from .manifest import MANIFEST_FILE, load_manifest


def _drop_base() -> Path:
    return Path(os.environ.get("DROP_HOME") or Path.home() / ".drop")


# Temporary-directory roots. A page published from here serves from the source
# path (drop does not copy the content), so it 404s on the next reboot / tmp
# cleanup — exactly how agent scratch under /tmp/claude-* vanishes.
_EPHEMERAL_ROOTS = ("/tmp", "/var/tmp", "/dev/shm", "/private/tmp",
                    "/private/var/folders", "/var/folders")


def _is_ephemeral(path: Path) -> bool:
    """True if `path` is under a temporary directory wiped on reboot/cleanup."""
    try:
        p = str(Path(path).resolve())
    except OSError:
        p = str(path)
    roots = set(_EPHEMERAL_ROOTS)
    # The live OS temp dir (honours $TMPDIR) — covers non-standard locations.
    try:
        roots.add(str(Path(tempfile.gettempdir()).resolve()))
    except OSError:
        pass
    return any(p == r or p.startswith(r + os.sep) for r in roots)


def _server_port() -> str | None:
    """The static server's real local port (systemd.env DROP_PORT, or the port file)."""
    base = _drop_base()
    env_file = base / "systemd.env"
    if env_file.exists():
        try:
            for line in env_file.read_text().splitlines():
                if line.startswith("DROP_PORT="):
                    p = line.split("=", 1)[1].strip()
                    if p:
                        return p
        except OSError:
            pass
    port_f = base / "port"
    if port_f.exists():
        try:
            p = port_f.read_text().strip()
            if p:
                return p
        except OSError:
            pass
    return None


def _resolve_public_base(explicit: str | None = None) -> tuple[str, bool, str]:
    """Resolve the static server's public base URL.

    Returns (base_url, shareable, source). `shareable` is False only for a
    loopback address (reachable, but not from outside — caller should point the
    user at their tunnel/tailnet).

    Priority (authoritative first, guesses last):
      explicit → $DROP_PUBLIC_URL → ~/.drop/base_url → tunnel.json (drop start)
      → static.tunnel.log → host/port files → loopback on the REAL port.

    We never guess a public `IP:8080` anymore — on a systemd deployment that
    address is whatever else owns :8080 (e.g. a legacy web server), so handing
    it out gives a dead/foreign link. When nothing authoritative is known we
    fall back to loopback and flag it not-shareable.
    """
    if explicit:
        return (explicit.rstrip("/"), True, "--base-url")
    base = _drop_base()

    env_url = os.environ.get("DROP_PUBLIC_URL", "").strip()
    if env_url:
        return (env_url.rstrip("/"), True, "$DROP_PUBLIC_URL")

    if config.PUBLIC_URL_FILE.exists():
        try:
            url = config.PUBLIC_URL_FILE.read_text().strip()
            if url:
                return (url.rstrip("/"), True, "base_url file")
        except OSError:
            pass

    tunnel_json = base / "tunnel.json"
    if tunnel_json.exists():
        try:
            url = json.loads(tunnel_json.read_text()).get("url", "").strip()
            if url:
                return (url.rstrip("/"), True, "tunnel.json")
        except (OSError, json.JSONDecodeError):
            pass

    # systemd deployment (drop-install-env) never runs `drop start`, so the
    # tunnel URL lives in the tunnel log. NOTE: this log can be stale (a quick
    # tunnel that cloudflare has since reaped) — `drop status` health-probes it.
    tunnel_log = base / "logs" / "static.tunnel.log"
    if tunnel_log.exists():
        try:
            urls = _URL_PATTERN.findall(tunnel_log.read_text(errors="replace"))
            if urls:
                # LAST match — the freshest tunnel. The log accumulates across
                # restarts, so .search() (first match) returns a long-dead URL.
                return (urls[-1].rstrip("/"), True, "static.tunnel.log")
        except OSError:
            pass

    host_f, port_f = base / "host", base / "port"
    if host_f.exists() and port_f.exists():
        try:
            host = host_f.read_text().strip()
            port = port_f.read_text().strip()
            if host and port:
                shareable = host not in ("127.0.0.1", "localhost")
                return (f"http://{host}:{port}", shareable, "host/port files")
        except OSError:
            pass

    port = _server_port() or str(config.DEFAULT_SERVER_PORT)
    return (f"http://127.0.0.1:{port}", False, "loopback (no public URL set)")


def _external_base_url() -> str | None:
    """The public tunnel's base URL (for --external / --public shares), or None
    if no tunnel is known. Unlike `_static_base_url`, this deliberately skips
    the base_url file / tailnet address and reads the tunnel directly:
    tunnel.json (drop start) → static.tunnel.log (systemd deployment).

    A managed named tunnel (~/.drop/managed_tunnel, e.g. drop.powrd.cc) wins
    over any recorded quick tunnel."""
    managed = utils.managed_tunnel_url()
    if managed:
        return managed
    base = _drop_base()
    tunnel_json = base / "tunnel.json"
    if tunnel_json.exists():
        try:
            url = json.loads(tunnel_json.read_text()).get("url", "").strip()
            if url:
                return url.rstrip("/")
        except (OSError, json.JSONDecodeError):
            pass
    tunnel_log = base / "logs" / "static.tunnel.log"
    if tunnel_log.exists():
        try:
            urls = _URL_PATTERN.findall(tunnel_log.read_text(errors="replace"))
            if urls:
                return urls[-1].rstrip("/")
        except OSError:
            pass
    return None


def _static_base_url(explicit: str | None = None) -> tuple[str, bool]:
    """(base_url, shareable) — thin wrapper over _resolve_public_base for callers
    that don't need the resolution source."""
    url, shareable, _src = _resolve_public_base(explicit)
    return (url, shareable)


__doc__ = """\
drop - agent instant drop.

Drop any file, app, or prototype to your human. Password-protected by default.

Examples:
    drop start                                          # Start static server
    drop add ./report.html                              # Publish tailnet-only (no password)
    drop add ./report.html --external                   # Share out: tunnel link + auto-password
    drop add ./report.html --public                     # Public, no password (served over the tunnel)
    drop add ./bin --run "..." --port N                 # App + auto basic auth
    drop list                                           # List from cwd
    drop remove abc123                                  # Remove
    drop stop                                           # Stop server
"""


# ---- helpers ----

def _err(msg: str, hint: str | None = None) -> int:
    print(f"Error: {msg}", file=sys.stderr)
    if hint:
        print(f"  Hint: {hint}", file=sys.stderr)
    return 1


def _parse_auth_spec(spec: str) -> tuple[str, str | None, str | None]:
    parts = spec.split(":", 2)
    scheme = parts[0]
    if scheme != "basic":
        raise ValueError(f"unsupported auth scheme: {scheme!r} (only 'basic' supported)")
    if len(parts) == 1:
        return ("basic", None, None)
    if len(parts) == 3:
        user, password = parts[1], parts[2]
        if not user or not password:
            raise ValueError("--auth basic:user:pass requires non-empty user and password")
        return ("basic", user, password)
    raise ValueError("--auth format: 'basic' or 'basic:user:pass'")


def _print_start_result(result) -> int:
    if result.error:
        return _err(result.error, hint=result.hint)
    for w in result.warnings:
        print(f"Warning: {w}", file=sys.stderr)
    print(f"App started: {result.url}")
    if result.creds:
        user, pw = result.creds
        print(f"  Auth: basic ({user} / {pw})")
    return 0


# ---- commands ----

def cmd_add(args) -> int:
    source = Path(args.path).resolve()
    if not source.exists():
        return _err(f"{args.path} not found")

    # Ephemeral-source guard: publishing from /tmp (where agents stage scratch
    # files) makes a link that 404s on the next reboot/tmp-cleanup, because drop
    # serves from the source path — it does not copy. Refuse so an agent stops
    # and asks the owner rather than shipping a disappearing link; --allow-tmp
    # is the owner's knowing override for a genuinely throwaway drop.
    if _is_ephemeral(source) and not getattr(args, "allow_tmp", False):
        return _err(
            f"{source} is under a temporary directory — it is wiped on the next "
            f"reboot/cleanup, so the drop link would 404.",
            hint="Copy it somewhere durable (e.g. under ~/) and publish that. "
                 "If you really mean this throwaway file, pass --allow-tmp.",
        )

    is_app = bool(args.run)
    if is_app and not args.port:
        return _err("--port is required when using --run")
    if args.port and not args.run:
        return _err("--run is required when using --port")

    # Flag validation
    if args.auth is not None and not is_app:
        return _err("--auth only applies to apps (use with --run)")
    if args.public and args.password is not None:
        return _err("cannot combine --password with --public")
    if args.public and args.auth is not None:
        return _err("cannot combine --auth with --public")
    if getattr(args, "external", False) and is_app:
        return _err("--external applies to static drops, not apps "
                    "(apps use --auth/--public)")
    if args.auth is not None and args.password is not None:
        return _err("cannot combine --auth (apps) with --password (static)")
    # An explicit empty password would publish a state-B page whose blank
    # password passes over the tunnel — while the CLI prints "tailnet-only".
    if (not args.public and args.password is not None
            and args.password is not True and not str(args.password).strip()):
        return _err(
            "--password cannot be empty",
            hint="omit --password for a tailnet-only page, or pass a value "
                 "(or a bare --password) for a generated one.",
        )
    if getattr(args, 'rewrite_host', False):
        if not is_app:
            return _err("--rewrite-host only applies to apps")
        if args.public:
            return _err("--rewrite-host requires the proxy (cannot combine with --public)")
    if getattr(args, 'allow_side_door', False) and not is_app:
        return _err("--allow-side-door only applies to apps (use with --run)")

    # Directory requires manifest (for static only)
    if source.is_dir() and not is_app:
        m = load_manifest(source)
        if m is None:
            return _err(
                f"Directory requires {MANIFEST_FILE} manifest",
                hint=f"Create {source / MANIFEST_FILE} with allowed file patterns.",
            )

    # Dedupe re-publishes of the same STATIC source: return the existing page
    # instead of spawning a new id/password each time (the server serves the file
    # live, so the same path is always the same link). --new forces a fresh one.
    # Apps are NOT deduped — same file with a different --run/--port is a distinct
    # registration; accidental collisions are caught by the name-uniqueness guard.
    if not is_app and not getattr(args, "new", False):
        existing = storage.find_by_source(source, "static")
        if existing:
            pid, pg = existing
            # Don't hand back the existing link when the caller asked for an
            # exposure the page doesn't have (e.g. --external on a tailnet-only
            # page) — that link 404s over the tunnel. Point at update / --new.
            wants_public = args.public
            wants_password = getattr(args, "external", False) or args.password is not None
            if ((wants_public and not pg.is_public)
                    or (wants_password and not pg.password_hash)):
                return _err(
                    f"{source} is already published as "
                    f"{'public' if pg.is_public else 'tailnet-only'} "
                    f"(page {pid[:8]}); its link won't change its exposure.",
                    hint=f"Change it: 'drop update {pid[:8]} "
                         f"{'--public' if wants_public else '--external'}'. "
                         f"Or publish a separate page: 'drop add --new'.",
                )
            base, _sh = _static_base_url(getattr(args, "base_url", None))
            suffix = f"/p/{pid}/{pg.name}/" if pg.name else f"/p/{pid}/"
            print(f"Already published (same source): {base}{suffix}")
            lock = ("" if pg.password_hash
                    else "  (public)" if pg.is_public
                    else "  (tailnet-only)")
            print(f"  Same path → same link, content served live.{lock}")
            print(f"  Rotate the password: 'drop update {pid[:8]} --password'. "
                  f"Fresh page: 'drop add --new'.")
            return 0

    page_id = utils.generate_page_id()

    # Resolve auth/password
    auth_block = None
    auth_creds_shown = None
    password_hash = ""
    plaintext_pw = None
    if is_app:
        if args.public:
            pass
        elif args.auth is not None:
            try:
                scheme, user, raw_pw = _parse_auth_spec(args.auth)
            except ValueError as e:
                return _err(str(e))
            if user is None:
                user, raw_pw = generate_auth_creds()
            auth_block = storage.AuthConfig(scheme=scheme, user=user,
                                             password_hash=hash_password(raw_pw))
            auth_creds_shown = (user, raw_pw)
        else:
            user, raw_pw = generate_auth_creds()
            auth_block = storage.AuthConfig(scheme="basic", user=user,
                                             password_hash=hash_password(raw_pw))
            auth_creds_shown = (user, raw_pw)
    else:
        if args.public:
            pass  # no password; is_public → served over the tunnel too
        elif args.password is not None:
            raw_pw = (args.password if args.password is not True
                      else generate_password(config.STATIC_PASSWORD_LENGTH))
            plaintext_pw = raw_pw
            password_hash = hash_password(raw_pw)
        elif getattr(args, "external", False):
            # Exposed over the public tunnel → protect with a password by default.
            raw_pw = generate_password(config.STATIC_PASSWORD_LENGTH)
            plaintext_pw = raw_pw
            password_hash = hash_password(raw_pw)
        # else: default → no password → tailnet-only (server 404s the tunnel)

    page = storage.Page(
        page_id=page_id,
        source=source,
        type="app" if is_app else "static",
        name=args.name or "",
        description=args.desc or "",
        is_public=bool(args.public),
        password_hash=password_hash,
        password=plaintext_pw or "",
        back_bar=not getattr(args, "no_back_bar", False),
        run_cmd=args.run or "",
        port=args.port or 0,
        auth=auth_block,
        allow_side_door=bool(getattr(args, 'allow_side_door', False)),
        rewrite_host=bool(getattr(args, 'rewrite_host', False)),
    )
    try:
        storage.add_page(page)
    except ValueError as e:
        return _err(str(e))

    # Best-effort warm: an image/PDF thumb is fast and browserless, so build it
    # now for an instant first gallery open. Never blocks or fails the add; HTML
    # pages are left to lazy render / `drop gallery warm`.
    try:
        from . import thumbs
        if thumbs._is_doc_file(page):
            thumbs.render(page, "")
    except Exception:
        pass

    if is_app:
        host = utils.detect_ip()
        url = f"http://{host}:{args.port}/"
        print(f"App registered: {url}")
        if auth_creds_shown:
            user, raw_pw = auth_creds_shown
            print(f"  Auth: basic ({user} / {raw_pw})")
        elif args.public:
            print("  (public — no auth)")
        print(f"Run 'drop start {args.name or page_id}' to start the app")
    else:
        want_external = bool(getattr(args, "external", False) or args.public)
        ext_missing = False
        if getattr(args, "base_url", None):
            base, shareable = _static_base_url(args.base_url)
        elif want_external:
            ext = _external_base_url()
            if ext:
                base, shareable = ext, True
            else:
                base, shareable = _static_base_url(None)
                ext_missing = True
        else:
            base, shareable = _static_base_url(None)
        suffix = f"/p/{page_id}/{args.name}/" if args.name else f"/p/{page_id}/"
        url = f"{base}{suffix}"
        print(f"Published: {url}")
        if ext_missing:
            print("  Note: no public tunnel is up yet — the link shown is the "
                  "tailnet one. Start a tunnel ('drop tunnel') to share "
                  "externally.", file=sys.stderr)
        elif not shareable:
            print("  Note: this is the server's local address. Share via your "
                  "tunnel/tailnet URL, or pass --base-url.", file=sys.stderr)
        if plaintext_pw:
            print(f"Password: {plaintext_pw}")
        elif args.public:
            print("  (public — no password, reachable over the tunnel)")
        else:
            print("  (tailnet-only — no password; blocked on the public tunnel)")

    return 0


def cmd_remove(args) -> int:
    matches = storage.matching_page_ids(args.id)
    if len(matches) > 1:
        return _err(
            f"'{args.id}' is ambiguous — matches {len(matches)} pages",
            hint="Use a longer prefix or the full id: "
                 + ", ".join(m[:8] for m in matches),
        )
    # Stop a running app first — otherwise removing the record orphans the app
    # process, its basic-auth proxy and cloudflared, leaving the tunnel URL live.
    page = storage.get_page(args.id)
    if page is not None and page.type == "app":
        try:
            app_lifecycle.stop_app(page)
        except Exception:
            pass
    if storage.remove_page(args.id):
        print(f"Removed: {args.id}")
        return 0
    return _err(f"page {args.id} not found")


def cmd_list(args) -> int:
    pages = storage.list_pages()
    if not pages:
        print("No pages published")
        return 0
    cwd = Path.cwd().resolve()
    static_base, _shareable = _static_base_url()
    _host_cache: list[str] = []

    def _host() -> str:
        # Lazy: detect_ip() hits the network (~2s). Only pay it when an app row
        # actually needs a fallback URL, so `drop list` stays fast/offline-safe.
        if not _host_cache:
            _host_cache.append(utils.detect_ip())
        return _host_cache[0]

    for pid, page in pages.items():
        if not args.all:
            try:
                if not page.source.is_relative_to(cwd):
                    continue
            except (ValueError, OSError):
                continue
        rt = runtime.get_runtime(pid)
        # Status indicator for apps
        if page.type == "app":
            if rt.is_app_alive():
                broken = []
                if page.auth and rt.proxy_pid > 0 and not rt.is_proxy_alive():
                    broken.append("proxy")
                if rt.tunnel_pid > 0 and not rt.is_tunnel_alive():
                    broken.append("tunnel")
                status = f"[degraded: {'+'.join(broken)} down]" if broken else "[running]"
            elif rt.app_pid > 0:
                status = "[crashed]"
            else:
                status = "[stopped]"
            auth_tag = " [auth]" if page.auth else ""
            url = rt.tunnel_url or f"http://{_host()}:{page.port}/"
            lock = "" if page.auth else " (public)"
            print(f"{pid[:8]}  [app] {status}{auth_tag}  {url}{lock}")
        else:
            base = rt.tunnel_url or static_base
            if page.name:
                url = f"{base}/p/{pid}/{page.name}/"
            else:
                url = f"{base}/p/{pid}/"
            lock = ("" if page.password_hash
                    else " (public)" if page.is_public
                    else " (tailnet-only)")
            print(f"{pid[:8]}    {url}{lock}")
        if page.description:
            print(f"  {page.description}")
        print(f"  Source: {page.source}")
        if page.type == "app":
            print(f"  Run: {page.run_cmd}")
    return 0


def cmd_index_password(args) -> int:
    """Set (or clear) the dashboard/index password.

    The dashboard lists every published page. Over the public tunnel it is
    always 404 (tailnet-only surface). On the tailnet it enumerates freely with
    NO password by default; set one here only when you want the listing gated
    even on the tailnet (e.g. you let someone else into it). Clearing it returns
    to free tailnet enumeration.
    """
    base = _drop_base()
    base.mkdir(parents=True, exist_ok=True)
    hash_file = base / "index.hash"
    if args.clear:
        if hash_file.exists():
            hash_file.unlink()
        print("Index password cleared — the dashboard enumerates freely on the "
              "tailnet again (still 404 over the tunnel).")
        return 0
    raw_pw = args.password or generate_password(config.STATIC_PASSWORD_LENGTH)
    hash_file.write_text(hash_password(raw_pw))
    print(f"Index password set: {raw_pw}")
    print("The dashboard now requires this password, even on the tailnet.")
    return 0


def cmd_index_path(args) -> int:
    """Set / show / clear the secret dashboard path.

    When set, the dashboard is served ONLY at /<segment>/ and `/` returns 404 —
    a pure-obscurity layer on top of the tailnet gate. `--clear` moves it back
    to `/`; `--random` generates a segment; no args prints the current state.
    """
    base = _drop_base()
    base.mkdir(parents=True, exist_ok=True)
    f = base / "index_path"
    if getattr(args, "clear", False):
        f.unlink(missing_ok=True)
        print("Secret path cleared — the dashboard is back at /.")
        return 0
    seg = getattr(args, "segment", None)
    if getattr(args, "random", False):
        seg = "dash-" + generate_password(10).lower()
    if seg:
        seg = seg.strip().strip("/")
        if "/" in seg or not seg:
            print("Segment must be a single path component (no '/').", file=sys.stderr)
            return 2
        f.write_text(seg + "\n")
        print(f"Dashboard moved to /{seg}/ — / now returns 404.")
        return 0
    cur = f.read_text().strip().strip("/") if f.exists() else ""
    print(f"Dashboard path: /{cur}/" if cur else "Dashboard path: / (no secret path set)")
    return 0


def cmd_index_otp(args) -> int:
    """Enrol / show / disable the master TOTP that gates the dashboard over the
    public tunnel and unlocks any shared page (owner-bypass).

    `--on` enrols (idempotent) and prints the secret, the otpauth:// string and
    a scannable QR for 1Password / Google Authenticator. `--off` removes it. No
    flag prints the current state (and the otpauth:// string when on).
    """
    import socket
    from . import otp

    label = f"drop ({socket.gethostname()})"
    if getattr(args, "off", False):
        otp.disable()
        print("External OTP disabled — the dashboard is tailnet-only again "
              "(404 over the tunnel) and shared pages need their own password.")
        return 0
    if getattr(args, "on", False):
        secret = otp.enable()
        uri = otp.provisioning_uri(secret, label)
        print("External OTP enabled. Scan this in your authenticator "
              "(1Password / Google Authenticator):\n")
        print(otp.qr_ascii(uri))
        print(f"\notpauth URI: {uri}")
        print(f"secret:      {secret}")
        print("\nThe dashboard is now reachable over the tunnel behind a code, "
              "and a valid code opens any shared page.")
        return 0
    secret = otp.read_secret()
    if secret:
        print("External OTP: on")
        print(f"otpauth URI: {otp.provisioning_uri(secret, label)}")
    else:
        print("External OTP: off (dashboard is tailnet-only; use --on to enable)")
    return 0


def cmd_gallery(args) -> int:
    """Toggle the `/` preview gallery (a flag file in ~/.drop).

    On: `/` shows a grid of live-iframe previews of every shared link with a
    list/preview toggle, and each served HTML page gets a '← drop' back bar.
    The dashboard still needs an index password to enumerate anything.
    """
    base = _drop_base()
    base.mkdir(parents=True, exist_ok=True)
    flag = base / "gallery.on"
    state = (getattr(args, "state", None) or "status").lower()
    if state == "on":
        flag.write_text("on\n")
        print("Gallery enabled. The dashboard now shows previews of all shared "
              "links (list/preview toggle), and each drop page gets a '← drop' back bar.")
    elif state == "off":
        flag.unlink(missing_ok=True)
        print("Gallery disabled. / is the plain list again.")
    elif state == "warm":
        from . import thumbs
        base = f"http://127.0.0.1:{_server_port() or config.DEFAULT_SERVER_PORT}"
        built = skipped = unsupported = 0
        for _pid, page in storage.list_pages().items():
            if not thumbs.can_thumb(page):
                unsupported += 1
            elif not getattr(args, "force", False) and thumbs.is_fresh(page):
                skipped += 1
            elif thumbs.render(page, base) is not None:
                built += 1
            else:
                unsupported += 1
        print(f"Gallery thumbnails: built {built}, skipped {skipped}, "
              f"unsupported {unsupported}.")
        if unsupported and thumbs.find_browser() is None:
            print("  (HTML pages need a headless browser — run drop-install-browser.)")
    elif state == "status":
        print(f"Gallery: {'on' if flag.exists() else 'off'}")
    else:
        print(f"unknown state '{state}' (use: on | off | status)", file=sys.stderr)
        return 2
    return 0


def _probe_url(url: str, timeout: float = 3.0) -> tuple[bool, str]:
    """Best-effort liveness probe. Returns (alive, detail). A cloudflare quick
    tunnel whose process is alive but whose tunnel cloudflare has reaped answers
    with a connection error / 5xx — that's how we surface a 'zombie' tunnel."""
    import urllib.request
    import urllib.error
    req = urllib.request.Request(url, method="HEAD")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return (True, f"HTTP {r.status}")
    except urllib.error.HTTPError as e:
        # A Cloudflare *edge* error means the tunnel/origin is down — NOT that we reached the
        # app. 530 (cloudflared disconnected — the classic zombie), 502/504, and 520–527 are all
        # Cloudflare-generated; treat them as DEAD so the heal actually restarts. Any other status
        # (401/403/404, 2xx, 3xx) means the origin answered → the tunnel is live. (Previously this
        # returned alive for EVERY code, so a 530 zombie was reported "healthy" and never healed.)
        cf_edge_down = e.code in (502, 504, 530) or 520 <= e.code <= 527
        return (not cf_edge_down, f"HTTP {e.code}")
    except Exception as e:  # URLError, timeout, connection reset, DNS…
        return (False, f"unreachable ({type(e).__name__})")


def _tailnet_url(port: str | None) -> str | None:
    """Best-effort tailnet URL from `tailscale serve status`. Returns the mapping
    whose backend is our port, else the first served URL. None if tailscale/serve
    isn't set up.

    `tailscale serve status` puts the URL and its proxy target on ADJACENT lines:
        https://host.ts.net:9443 (tailnet only)
        |-- / proxy http://127.0.0.1:8090
    so we pair each header URL with the 127.0.0.1:<port> on the lines beneath it.
    """
    import re as _re
    import subprocess
    try:
        out = subprocess.run(["tailscale", "serve", "status"],
                             capture_output=True, text=True, timeout=4).stdout
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        return None
    header = _re.compile(r"^(https://[^\s|]+\.ts\.net(?::\d+)?)\b")
    first = None
    current = None
    for line in out.splitlines():
        h = header.match(line.strip())
        if h:
            current = h.group(1).rstrip("/")
            if first is None:
                first = current
            continue
        if port and current and _re.search(rf"127\.0\.0\.1:{port}\b", line):
            return current
    return first


def cmd_unfurl(args) -> int:
    """Show (or reset) the unique-UA tally of external requests to public pages.

    Each row: request count, whether drop recognised it as a link-preview
    crawler (and so served the og card), last seen, and the User-Agent. Use it
    to spot preview bots missing from unfurl.CRAWLER_TOKENS.
    """
    from . import unfurl
    if getattr(args, "reset", False):
        unfurl.reset_tally()
        print("UA tally cleared.")
        return 0
    data = unfurl.load_tally()
    if not data:
        print("No user-agents recorded yet (external requests to --public pages "
              "are tallied here).")
        return 0
    rows = sorted(data.items(), key=lambda kv: (-int(kv[1].get("count", 0)), kv[0]))
    width = 80
    print(f"{'COUNT':>7}  {'CRAWLER':<7}  {'LAST SEEN':<25}  USER-AGENT")
    for ua, e in rows:
        shown = ua if len(ua) <= width else ua[:width - 1] + "…"
        print(f"{int(e.get('count', 0)):>7}  {'yes' if e.get('crawler') else 'no':<7}  "
              f"{e.get('last_seen', ''):<25}  {shown}")
    print(f"\n{len(rows)} distinct user-agent(s). Crawler = served the link-preview "
          f"card. Tally: {unfurl.tally_path()}")
    return 0


def cmd_status(args) -> int:
    base = _drop_base()
    pages = storage.list_pages()
    port = _server_port()

    # Static server liveness
    srv_pid_f = base / "server.pid"
    srv_state = "not running"
    if srv_pid_f.exists():
        try:
            pid = int(srv_pid_f.read_text().strip())
            os.kill(pid, 0)
            srv_state = f"running (pid {pid})"
        except (OSError, ValueError):
            srv_state = "stale pid (not running)"
    elif port:
        srv_state = "systemd (see: systemctl --user status drop)"
    print(f"Server:   127.0.0.1:{port or config.DEFAULT_SERVER_PORT}  [{srv_state}]")

    # Resolved public base URL (what `drop add` will actually print)
    pub, shareable, src = _resolve_public_base()
    tag = "" if shareable else "  ⚠ loopback — not shareable"
    print(f"Public:   {pub}  [source: {src}]{tag}")

    # Tailnet (stable path)
    tnet = _tailnet_url(port)
    if tnet:
        print(f"Tailnet:  {tnet}")

    # Cloudflare tunnel + health (reveals the '20-day zombie': process up, tunnel dead)
    tunnel_log = base / "logs" / "static.tunnel.log"
    tunnel_url = None
    if (base / "tunnel.json").exists():
        try:
            tunnel_url = json.loads((base / "tunnel.json").read_text()).get("url", "").strip() or None
        except (OSError, json.JSONDecodeError):
            pass
    if not tunnel_url and tunnel_log.exists():
        try:
            urls = _URL_PATTERN.findall(tunnel_log.read_text(errors="replace"))
            tunnel_url = urls[-1] if urls else None  # freshest, not first
        except OSError:
            pass
    if tunnel_url:
        alive, detail = _probe_url(tunnel_url)
        verdict = detail if alive else f"DEAD ({detail}) — restart the tunnel"
        print(f"Tunnel:   {tunnel_url}  [{verdict}]")
    else:
        print("Tunnel:   none (cloudflare quick-tunnel not recorded)")

    print(f"Pages:    {len(pages)} registered")
    return 0


def cmd_cleanup(args) -> int:
    pages = storage.list_pages()
    removed = []
    for pid, page in list(pages.items()):
        if not page.source.exists():
            removed.append(pid)
            storage.remove_page(pid)
    if removed:
        for pid in removed:
            print(f"Removed: {pid} (source deleted)")
        print(f"Cleaned {len(removed)} stale entries")
    else:
        print("No stale entries found")
    return 0


def cmd_logs(args) -> int:
    page = storage.get_page(args.name)
    if not page:
        return _err(f"'{args.name}' not found")

    # Determine which log to read
    if args.proxy:
        role = "proxy"
    elif args.tunnel:
        role = "tunnel"
    else:
        role = "app"

    import os
    home_env = os.environ.get("DROP_HOME")
    base = Path(home_env) if home_env else Path.home() / ".drop"
    log_file = base / "logs" / f"{page.page_id}.{role}.log"

    if not log_file.exists():
        return _err(f"no {role} log for '{args.name}' (file: {log_file})")

    if args.follow:
        # Tail -f equivalent
        import time
        with open(log_file, "r", errors="replace") as f:
            f.seek(0, 2)  # end
            try:
                while True:
                    line = f.readline()
                    if line:
                        sys.stdout.write(line)
                        sys.stdout.flush()
                    else:
                        time.sleep(0.2)
            except KeyboardInterrupt:
                return 0
    else:
        print(log_file.read_text(errors="replace"))
        return 0


def cmd_start(args) -> int:
    if args.name:
        page = storage.get_page(args.name)
        if not page:
            return _err(f"'{args.name}' not found")
        if page.type != "app":
            return _err(f"'{args.name}' is not an app (use 'drop start' for server)")
        result = app_lifecycle.start_app(
            page,
            auth_insecure=getattr(args, 'auth_insecure', False),
            no_tunnel=getattr(args, 'no_tunnel', False),
        )
        return _print_start_result(result)
    # No name → start static server. Preserve the already-configured port when
    # --port isn't given, so `drop start` never resets a customized port to the
    # default and breaks the running unit/tunnel.
    port = (args.port or server_lifecycle.read_configured_port()
            or config.DEFAULT_SERVER_PORT)
    # The server binds loopback (DROP_HOST or 127.0.0.1; see run_server) — it is
    # reached via `tailscale serve`/a tunnel, not a LAN IP. Print the host it
    # actually binds, not a guessed detect_ip() URL that nothing listens on.
    host = args.host or os.environ.get("DROP_HOST") or "127.0.0.1"
    result = server_lifecycle.start_server(
        port=port, host=host, no_tunnel=getattr(args, 'no_tunnel', False),
    )
    if result.error:
        return _err(result.error, hint=result.hint)
    print(f"Server started: {result.url}")
    return 0


def cmd_stop(args) -> int:
    if args.name:
        page = storage.get_page(args.name)
        if not page:
            return _err(f"'{args.name}' not found")
        if page.type != "app":
            return _err(f"'{args.name}' is not an app")
        app_lifecycle.stop_app(page)
        print(f"Stopped: {args.name}")
        return 0
    server_lifecycle.stop_server()
    print("Server stopped")
    return 0


def cmd_update(args) -> int:
    page = storage.get_page(args.id)
    if page is None:
        return _err(f"page '{args.id}' not found")
    changed, new_pw = [], None
    if args.desc is not None:
        page.description = args.desc
        changed.append("desc")
    if args.name is not None:
        page.name = args.name
        changed.append("name")
    if args.password is not None:
        if page.type != "static":
            return _err("--password updates static-page passwords "
                        "(apps set auth via --auth at add time)")
        raw = (args.password if args.password is not True
               else generate_password(config.STATIC_PASSWORD_LENGTH))
        page.password_hash = hash_password(raw)
        page.password = raw
        new_pw = raw
        changed.append("password")
    back_bar = getattr(args, "back_bar", None)
    if back_bar is not None:
        if page.type != "static":
            return _err("--back-bar/--no-back-bar applies to static pages only")
        page.back_bar = back_bar
        changed.append(f"back-bar {'on' if back_bar else 'off'}")
    if not changed:
        return _err("nothing to update",
                    hint="pass --desc, --name, --password, and/or --back-bar/--no-back-bar")
    try:
        storage.update_page(page)
    except ValueError as e:
        return _err(str(e))
    if page.type == "static":
        base, _sh = _static_base_url()
        suffix = f"/p/{page.page_id}/{page.name}/" if page.name else f"/p/{page.page_id}/"
        print(f"Updated ({', '.join(changed)}): {base}{suffix}")
    else:
        print(f"Updated ({', '.join(changed)}): {page.page_id[:8]}")
    if new_pw:
        print(f"Password: {new_pw}")
    return 0


def _tunnel_recorded(base: Path) -> tuple[str | None, int | None]:
    """(url, pid) of the recorded static tunnel — tunnel.json first, else the
    freshest URL in the log (pid unknown)."""
    tj = base / "tunnel.json"
    if tj.exists():
        try:
            d = json.loads(tj.read_text())
            return (d.get("url") or None, d.get("pid"))
        except (OSError, json.JSONDecodeError):
            pass
    log_file = base / "logs" / "static.tunnel.log"
    if log_file.exists():
        try:
            urls = _URL_PATTERN.findall(log_file.read_text(errors="replace"))
            return (urls[-1] if urls else None, None)
        except OSError:
            pass
    return (None, None)


def cmd_tunnel(args) -> int:
    """Self-heal the static server's cloudflare tunnel: restart it, or ensure it's
    alive (probe → restart only if dead). Fixes the 'zombie' (process up, quick-
    tunnel reaped by cloudflare → dead URL)."""
    from .lifecycle.tunnel import start_tunnel, stop_tunnel
    base = _drop_base()
    port = _server_port() or str(config.DEFAULT_SERVER_PORT)
    log_file = base / "logs" / "static.tunnel.log"
    tunnel_json = base / "tunnel.json"
    managed_file = base / "managed_tunnel"

    # `drop tunnel claim` / `release` — self-service magic subdomain (named
    # tunnel + DNS + service + pin) and its full teardown.
    if args.action in ("claim", "release"):
        from .lifecycle import named_tunnel as nt
        if args.action == "claim":
            res = nt.claim(name=getattr(args, "name", None),
                           zone=getattr(args, "zone", None) or nt.DEFAULT_ZONE,
                           port=getattr(args, "port", None))
            if res.error:
                return _err(res.error, hint=res.hint)
            print(f"Claimed: https://{res.fqdn}")
            for s in res.steps:
                print(f"  · {s}")
            print(f"  external shares now resolve to https://{res.fqdn}/p/<id>/")
            return 0
        res = nt.release()
        print("Released" + (f" https://{res.fqdn}" if res.fqdn else " (nothing claimed)"))
        for s in res.steps:
            print(f"  · {s}")
        return 0

    # `drop tunnel url [<URL>] [--clear]` — set / clear / show the managed
    # named-tunnel base. Handled first, so it works regardless of current state.
    if args.action == "url":
        if getattr(args, "clear", False):
            if managed_file.exists():
                managed_file.unlink()
                print("Managed tunnel cleared — quick tunnels back in use.")
            else:
                print("No managed tunnel set.")
            return 0
        value = getattr(args, "value", None)
        if not value:
            cur = utils.managed_tunnel_url()
            print(cur if cur else "No managed tunnel set.")
            return 0
        url = value.rstrip("/")
        if not url.startswith(("http://", "https://")):
            return _err("managed tunnel URL must start with http:// or https:// "
                        f"(got '{value}')")
        # Stop any recorded quick tunnel + drop its stale URL so it can't leak.
        _url, pid = _tunnel_recorded(base)
        if pid:
            stop_tunnel(int(pid))
        if tunnel_json.exists():
            try:
                tunnel_json.unlink()
            except OSError:
                pass
        utils.atomic_write_text(managed_file, url + "\n")
        print(f"Managed tunnel set: {url}")
        print(f"  external shares now resolve to {url}/p/<id>/")
        return 0

    # A managed named tunnel (drop.powrd.cc) is run by its own service, not drop.
    # Never spawn/rotate a quick tunnel under it.
    managed = utils.managed_tunnel_url()
    if managed:
        if args.action == "restart":
            return _err(f"external tunnel is managed ({managed}) — drop does not "
                        f"restart it; restart its own service instead",
                        hint="systemctl --user restart drop-tunnel")
        alive, detail = _probe_url(managed)
        if alive:
            print(f"Managed tunnel healthy: {managed}  [{detail}]")
            return 0
        print(f"Managed tunnel UNREACHABLE: {managed}  [{detail}]")
        print("  (drop does not manage it — check: "
              "systemctl --user status drop-tunnel)")
        return 1

    if args.action == "ensure":
        url, _pid = _tunnel_recorded(base)
        if url:
            alive, detail = _probe_url(url)
            if alive:
                print(f"Tunnel healthy: {url}  [{detail}]")
                return 0
        print("Tunnel dead/absent — restarting…")

    # (restart, or ensure that fell through) — kill the recorded tunnel, rotate
    # the log so only the fresh URL remains, then spawn a new quick tunnel.
    _url, pid = _tunnel_recorded(base)
    if pid:
        stop_tunnel(int(pid))
    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        log_file.write_text("")
    except OSError:
        pass
    result = start_tunnel(int(port), log_file)
    if result is None:
        return _err("could not start cloudflared tunnel",
                    hint="is cloudflared installed? run drop-install-env")
    url, pid = result
    try:
        tunnel_json.write_text(json.dumps({"url": url, "pid": pid}))
    except OSError:
        pass
    print(f"Tunnel up: {url}")
    print("  (cloudflare quick-tunnels get a NEW random URL each restart — for a "
          "stable address prefer tailnet / set ~/.drop/base_url)")
    return 0


def cmd_doctor(args) -> int:
    import shutil
    import subprocess
    ok = True

    # 1. Multiple `drop` on PATH — the "old version silently wins" trap (short
    #    passwords, missing features). PATH order decides; first wins.
    found, seen = [], set()
    for d in os.environ.get("PATH", "").split(os.pathsep):
        cand = Path(d) / "drop"
        if cand.exists() and str(cand) not in seen:
            seen.add(str(cand))
            found.append(str(cand))
    if len(found) > 1:
        ok = False
        print(f"⚠ {len(found)} 'drop' on PATH — the FIRST wins, may be stale:")
        for f in found:
            print(f"    {f}")
        print("    → put the newest plugin bin first, or remove old cache dirs.")
    else:
        print(f"✓ drop on PATH: {found[0] if found else '(none found)'}")

    # 2. cloudflared
    cf = bool(shutil.which("cloudflared")) or (Path.home() / ".drop/bin/cloudflared").exists()
    print(f"{'✓' if cf else '⚠'} cloudflared: "
          f"{'present' if cf else 'missing — run drop-install-env for tunnels'}")

    # 3. systemd static server (Linux)
    try:
        st = subprocess.run(["systemctl", "--user", "is-active", "drop"],
                            capture_output=True, text=True, timeout=4).stdout.strip()
        if st:
            print(f"{'✓' if st == 'active' else '⚠'} drop.service: {st}")
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        pass

    # 4. Public URL + tunnel health
    pub, shareable, src = _resolve_public_base()
    print(f"{'✓' if shareable else '⚠'} public URL: {pub}  [{src}]")
    url, _pid = _tunnel_recorded(_drop_base())
    if url:
        alive, detail = _probe_url(url)
        print(f"{'✓' if alive else '⚠'} tunnel: {url}  "
              f"[{detail if alive else 'DEAD — drop tunnel restart'}]")
        ok = ok and alive

    return 0 if ok else 1


# ---- main ----

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Drop any file, app, or prototype to your human",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    try:
        from importlib.metadata import version as _pkg_version
        _ver = _pkg_version("agent-instant-drop")
    except Exception:
        _ver = "unknown"
    parser.add_argument("--version", action="version", version=f"%(prog)s {_ver}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_start = sub.add_parser("start", help="Start server or app")
    p_start.add_argument("name", nargs="?")
    p_start.add_argument("--port", "-p", type=int)
    p_start.add_argument("--host")
    p_start.add_argument("--no-tunnel", action="store_true")
    p_start.add_argument("--auth-insecure", action="store_true",
                         help="Allow cleartext basic auth without tunnel")
    p_start.set_defaults(func=cmd_start)

    p_stop = sub.add_parser("stop", help="Stop server or app")
    p_stop.add_argument("name", nargs="?")
    p_stop.set_defaults(func=cmd_stop)

    p_status = sub.add_parser("status", help="Show status")
    p_status.set_defaults(func=cmd_status)

    p_add = sub.add_parser("add", help="Publish file/folder/app "
                           "(static: tailnet-only by default; --external to share out)")
    p_add.add_argument("path")
    p_add.add_argument("--name", "-n")
    p_add.add_argument("--password", "-p", nargs="?", const=True, default=None)
    p_add.add_argument("--desc", "-d")
    p_add.add_argument("--run", "-r")
    p_add.add_argument("--port", type=int)
    p_add.add_argument("--auth", nargs="?", const="basic", default=None,
                       help="Basic auth for apps. 'basic' auto-gens, "
                            "'basic:user:pass' explicit. Apps only.")
    p_add.add_argument("--public", action="store_true",
                       help="Explicit opt-out from auth AND expose over the "
                            "tunnel (served externally with no password).")
    p_add.add_argument("--external", action="store_true",
                       help="Static only: expose over the public tunnel "
                            "(auto-password unless -p/--public), print the "
                            "tunnel link. Default (no flag) = tailnet-only, no "
                            "password.")
    p_add.add_argument("--rewrite-host", action="store_true",
                       help="Proxy rewrites http://localhost:<port> in text bodies.")
    p_add.add_argument("--allow-side-door", action="store_true",
                       help="Apps only: start even if the app binds a public "
                            "interface (auth then protects the tunnel only).")
    p_add.add_argument("--base-url",
                       help="Override the printed base URL (e.g. your tunnel/tailnet URL).")
    p_add.add_argument("--new", action="store_true",
                       help="Force a fresh page even if this source is already "
                            "published (default: reuse the existing link).")
    p_add.add_argument("--no-back-bar", action="store_true",
                       help="Static only: do NOT inject the '← drop' nav bar into "
                            "this page's HTML (default: injected).")
    p_add.add_argument("--allow-tmp", action="store_true",
                       help="Publish even from a temporary dir (/tmp, …). Default: "
                            "refused — a /tmp source is wiped on reboot and the link "
                            "would 404. Copy it somewhere durable first instead.")
    p_add.set_defaults(func=cmd_add)

    p_update = sub.add_parser("update",
                              help="Update an existing page in place (same URL)")
    p_update.add_argument("id")
    p_update.add_argument("--name", "-n")
    p_update.add_argument("--desc", "-d")
    p_update.add_argument("--password", "-p", nargs="?", const=True, default=None,
                          help="Rotate the static-page password (auto-gen if no value).")
    bb = p_update.add_mutually_exclusive_group()
    bb.add_argument("--back-bar", dest="back_bar", action="store_true", default=None,
                    help="Inject the '← drop' nav bar into this page's HTML.")
    bb.add_argument("--no-back-bar", dest="back_bar", action="store_false", default=None,
                    help="Stop injecting the '← drop' nav bar into this page.")
    p_update.set_defaults(func=cmd_update)

    p_tunnel = sub.add_parser("tunnel",
                              help="claim a magic stable domain, or manage the "
                                   "quick/managed tunnel")
    p_tunnel.add_argument("action", nargs="?",
                          choices=["restart", "ensure", "url", "claim", "release"],
                          default="ensure",
                          help="'claim' = self-service magic domain "
                               "(<adjective>-drop.<zone> + tunnel + service + pin); "
                               "'release' tears it down; 'url <URL>' pins a URL by "
                               "hand ('--clear' reverts); 'ensure'/'restart' drive "
                               "the quick tunnel.")
    p_tunnel.add_argument("value", nargs="?",
                          help="For 'url': the managed tunnel base URL "
                               "(e.g. https://drop.powrd.cc). Omit to show it.")
    p_tunnel.add_argument("--clear", action="store_true",
                          help="For 'url': clear the managed tunnel "
                               "(back to quick tunnels).")
    p_tunnel.add_argument("--name",
                          help="For 'claim': force a subdomain label "
                               "(default: a random <adjective>-drop).")
    p_tunnel.add_argument("--zone", help="For 'claim': DNS zone (default powrd.cc).")
    p_tunnel.add_argument("--port", type=int,
                          help="For 'claim': origin port (default: the server's port).")
    p_tunnel.set_defaults(func=cmd_tunnel)

    p_doctor = sub.add_parser("doctor", help="Diagnose PATH/version, cloudflared, URL, tunnel health")
    p_doctor.set_defaults(func=cmd_doctor)

    p_idx = sub.add_parser("index-password",
                           help="Set/clear the dashboard (/) password")
    p_idx.add_argument("password", nargs="?",
                       help="Password to set (auto-generated if omitted).")
    p_idx.add_argument("--clear", action="store_true",
                       help="Remove the index password (free tailnet enumeration).")
    p_idx.set_defaults(func=cmd_index_password)

    p_idxpath = sub.add_parser("index-path",
                               help="Set/show/clear a secret dashboard path (vs /)")
    p_idxpath.add_argument("segment", nargs="?",
                           help="Path segment to serve the dashboard at (/<segment>/).")
    p_idxpath.add_argument("--random", action="store_true",
                           help="Generate a random secret segment.")
    p_idxpath.add_argument("--clear", action="store_true",
                           help="Move the dashboard back to /.")
    p_idxpath.set_defaults(func=cmd_index_path)

    p_idxotp = sub.add_parser("index-otp",
                              help="Enrol/show/disable the master TOTP (external dashboard + page bypass)")
    p_idxotp.add_argument("--on", action="store_true",
                          help="Enrol (idempotent) and show the QR + otpauth URI.")
    p_idxotp.add_argument("--off", action="store_true",
                          help="Disable external OTP.")
    p_idxotp.set_defaults(func=cmd_index_otp)

    p_gallery = sub.add_parser("gallery",
                               help="Toggle the / preview gallery (on|off|status)")
    p_gallery.add_argument("state", nargs="?",
                           choices=["on", "off", "status", "warm"],
                           default="status",
                           help="on = preview grid + back bar; off = plain list; "
                                "warm = (re)build preview thumbnails; status (default)")
    p_gallery.add_argument("--force", action="store_true",
                           help="warm: rebuild every thumbnail, even fresh ones.")
    p_gallery.set_defaults(func=cmd_gallery)

    p_unfurl = sub.add_parser("unfurl",
                              help="Show the UA tally of external hits on public "
                                   "pages (link-preview tuning)")
    p_unfurl.add_argument("--reset", action="store_true", help="Clear the tally.")
    p_unfurl.set_defaults(func=cmd_unfurl)

    p_list = sub.add_parser("list", help="List published pages")
    p_list.add_argument("--all", "-a", action="store_true")
    p_list.set_defaults(func=cmd_list)

    p_remove = sub.add_parser("remove", help="Remove a page")
    p_remove.add_argument("id")
    p_remove.set_defaults(func=cmd_remove)

    p_cleanup = sub.add_parser("cleanup", help="Remove entries with deleted sources")
    p_cleanup.set_defaults(func=cmd_cleanup)

    p_logs = sub.add_parser("logs", help="Tail or print a page's log")
    p_logs.add_argument("name")
    p_logs.add_argument("--follow", "-f", action="store_true",
                        help="Tail -f mode (follow new lines)")
    p_logs.add_argument("--proxy", action="store_true", help="Show proxy log")
    p_logs.add_argument("--tunnel", action="store_true", help="Show tunnel log")
    p_logs.set_defaults(func=cmd_logs)

    args = parser.parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
