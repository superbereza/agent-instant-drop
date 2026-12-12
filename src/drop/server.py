"""Flask static-page server.

Routes:
  GET  /                            — index of all pages (shows name, not id)
  GET  /p/<page_id>/[filepath]     — serve content or login form
  POST /p/<page_id>/[filepath]     — accept password, set cookie

Auth: per-page password via cookie (drop_auth_<page_id>). Rate-limited
(3 attempts/min/IP/page) via auth.RateLimiter.

All user-influenced HTML is escaped via html.escape.
"""

import html
import io
import mimetypes
import os
import re
import threading
import time
import zipfile
from pathlib import Path

import markdown
from flask import (Flask, Response, abort, g, make_response, request,
                   send_file, stream_with_context)

from . import config, storage, otp, thumbs, unfurl
from .auth import (RateLimiter, verify_password, hash_password,
                   generate_password, sign_cookie, verify_cookie)
from .manifest import iter_published, load_manifest, safe_path
from .assets import (
    _INDEX_TEMPLATE,
    _GALLERY_TEMPLATE,
    _MD_TEMPLATE,
    _VIEW_SHELL_TMPL,
    _SHARE_SVG,
    _DOWNLOAD_SVG,
    _TRASH_SVG,
    _KEY_SVG,
    _LOCK_SVG,
    _GLOBE_SVG,
    _DOTS_SVG,
    _SHARE_ASSET,
    _OTP_CONTROL,
    _AUTH_FORM_TMPL,
    _PW_INPUT,
    _VIEW_BTN,
    _CODE_INPUT,
    _CONTINUE_BTN,
    _OTP_EXTRA,
    _OG_PAGE,
    _OG_IMAGE_META,
)


app = Flask(__name__)

# Two limiters guard every password endpoint:
#   _ip_limiter     — per (remote_addr, page): stops a single host hammering.
#   _global_limiter — per page regardless of IP: the real brute-force cap. It
#                     matters because all tunnel/tailscale traffic arrives as
#                     127.0.0.1, and because the source IP must never be taken
#                     from a client-controlled header (X-Forwarded-For spoofing).
_ip_limiter = RateLimiter(max_attempts=config.RL_PER_IP_MAX, window_sec=config.RL_WINDOW_SEC)
_global_limiter = RateLimiter(max_attempts=config.RL_GLOBAL_MAX, window_sec=config.RL_WINDOW_SEC)
# Master-TOTP guesses get their own far-stricter global bucket — the 10^6 code
# space is brute-forceable under the page-password budget (30/min ≈ 50% in 5d).
_otp_limiter = RateLimiter(max_attempts=config.RL_OTP_GLOBAL_MAX,
                           window_sec=config.RL_OTP_WINDOW_SEC)


def _client_ip() -> str:
    """Real TCP peer address. Never trust X-Forwarded-For here — it is fully
    client-controlled and was previously the rate-limit bypass."""
    return request.remote_addr or "0.0.0.0"


def _request_is_external() -> bool:
    """True if this request arrived over the public Cloudflare tunnel (vs the
    tailnet).

    The static server sits behind two reverse proxies on loopback —
    `tailscale serve` (trusted tailnet) and `cloudflared` (the public internet
    tunnel) — and both arrive as 127.0.0.1, so remote_addr cannot tell them
    apart. cloudflared stamps CF-Connecting-IP / CF-Ray on every origin request
    and the client cannot strip them, so their PRESENCE is a sound,
    un-bypassable "came from the public tunnel" signal: a real tunnel request
    can never be missing them (so a no-password page can never leak to the
    internet), while a tailnet client could at most spoof them to lock itself
    out (harmless). If you add another public ingress that does not set CF-*,
    extend this check."""
    return bool(request.headers.get("CF-Ray")
                or request.headers.get("CF-Connecting-IP"))


def _is_tailnet_only(page) -> bool:
    """A page with no password and not explicitly --public is served only over
    the tailnet; it must never be handed out over the public tunnel."""
    return not page.password_hash and not page.is_public


def _rate_ok(ip: str, page_key: str) -> bool:
    """True if this attempt is within both the global and per-IP limits."""
    if not _global_limiter.check_and_record("*", page_key):
        return False
    if not _ip_limiter.check_and_record(ip, page_key):
        return False
    return True


def _otp_rate_ok(ip: str) -> bool:
    """Rate gate for master-TOTP code guesses: the strict global OTP bucket AND
    the per-IP bucket. Used everywhere a `code` is checked."""
    if not _otp_limiter.check_and_record("*", "__otp__"):
        return False
    if not _ip_limiter.check_and_record(ip, "__otp__"):
        return False
    return True


def _from_served_page() -> bool:
    """True when this request was initiated by a served page (its Referer path
    is `/p/<id>/…`). Management POSTs must come from the dashboard, not from page
    content — this blocks a published page's JS, and the /_og chromium render of
    it, from driving /_share or /_index-otp (same-origin though they are).

    NOTE (whole-branch review #1, tracked follow-up): this fails OPEN on a
    missing/forged Referer — a hostile page using referrerPolicy:no-referrer can
    still reach management. Closing that fully needs an origin split (ruled out
    in R3) or a dashboard-only CSRF token; only matters when untrusted content is
    published. `drop index-path --random` mitigates in the meantime."""
    from urllib.parse import urlparse
    ref = request.headers.get("Referer")
    if ref:
        try:
            if (urlparse(ref).path or "").startswith("/p/"):
                return True
        except ValueError:
            return True
    return False


def _cookie_secure() -> bool:
    """Set the Secure flag on auth cookies in production (drop's real ingresses
    — tailscale serve and the Cloudflare tunnel — are HTTPS). Off under the test
    client, which speaks plain HTTP."""
    return not app.config.get("TESTING", False)


def _set_auth_cookie(resp, name: str, value: str, max_age: int) -> None:
    resp.set_cookie(name, value, max_age=max_age, httponly=True,
                    samesite="Lax", secure=_cookie_secure())


def _index_hash_file() -> Path:
    base = Path(os.environ.get("DROP_HOME") or Path.home() / ".drop")
    return base / "index.hash"


def _read_index_hash() -> str:
    """Hash of the index (dashboard) password, or '' if none configured."""
    f = _index_hash_file()
    if not f.exists():
        return ""
    try:
        return f.read_text().strip()
    except OSError:
        return ""


def _gallery_flag_file() -> Path:
    base = Path(os.environ.get("DROP_HOME") or Path.home() / ".drop")
    return base / "gallery.on"


def _gallery_enabled() -> bool:
    """Opt-in feature flag (`drop gallery on`): the `/` dashboard shows a
    preview grid of every shared link with a list/preview toggle, and each
    served drop page gets a '← drop' back bar. Off by default."""
    return _gallery_flag_file().exists()


def _index_path_file() -> Path:
    base = Path(os.environ.get("DROP_HOME") or Path.home() / ".drop")
    return base / "index_path"


def _index_segment() -> str:
    """Optional secret path segment for the dashboard (DROP_INDEX_PATH env or
    ~/.drop/index_path). When set, the dashboard is served ONLY at /<segment>/
    and `/` returns 404 — an obscurity layer on top of the tailnet gate. Empty
    (the default) keeps the dashboard at `/`."""
    seg = os.environ.get("DROP_INDEX_PATH", "").strip().strip("/")
    if seg:
        return seg
    f = _index_path_file()
    if f.exists():
        try:
            return f.read_text().strip().strip("/")
        except OSError:
            return ""
    return ""


def _dashboard_url() -> str:
    seg = _index_segment()
    return f"/{seg}/" if seg else "/"


# ---- Rendering helpers (templates live in assets.py) ----


_MERMAID_FENCE_RE = re.compile(
    r'<pre><code class="language-mermaid">(.*?)</code></pre>', re.DOTALL)

# Loaded only on pages that actually contain a diagram. mermaid.js reads the
# element's textContent, so the entity-escaped source the markdown renderer
# produced decodes back to the real diagram in the browser. securityLevel
# 'strict' (the default) keeps labels/click-handlers inert on shared pages.
_MERMAID_ASSETS = """\
<style>.md pre.mermaid{background:none;padding:0;text-align:center}</style>
<script type="module">
import mermaid from 'https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs';
const dark = matchMedia('(prefers-color-scheme: dark)').matches;
mermaid.initialize({startOnLoad:false, securityLevel:'strict', theme:dark?'dark':'default'});
mermaid.run({querySelector:'pre.mermaid'});
</script>
"""


def _mermaidize(body: str) -> tuple[str, bool]:
    """Rehome ```mermaid fenced blocks onto `<pre class="mermaid">` (the selector
    mermaid.js renders), leaving every other code fence alone. Returns the new
    body and whether any mermaid block was found."""
    found = False

    def repl(m: "re.Match[str]") -> str:
        nonlocal found
        found = True
        return '<pre class="mermaid">' + m.group(1) + "</pre>"

    return _MERMAID_FENCE_RE.sub(repl, body), found


def _markdown_page(text: str, title: str) -> str:
    """Render markdown `text` into a themed (light/dark, system-color) HTML doc."""
    body = markdown.markdown(text, extensions=["extra", "sane_lists"])
    body, has_mermaid = _mermaidize(body)
    if has_mermaid:
        body += "\n" + _MERMAID_ASSETS
    return _MD_TEMPLATE.format(title=html.escape(title), body=body)




def _view_shell(page_id: str, raw_url: str, mime: str, title: str,
                with_share: bool) -> str:
    """A thin HTML page that embeds a non-HTML file (PDF/image/…) and carries the
    floating pills, so back/share/download reach every page type. The embed loads
    the raw bytes from `raw_url` (same page + ?raw=1); Range is preserved there."""
    src = html.escape(raw_url)
    t = html.escape(title)
    if mime.startswith("image/"):
        inner = f'<img class="ds-view" src="{src}" alt="{t}">'
    else:
        inner = f'<iframe class="ds-view" src="{src}" title="{t}"></iframe>'
    doc = _VIEW_SHELL_TMPL.format(title=t, inner=inner)
    return _inject_back_bar(doc, page_id, with_share)


def _page_url(pid: str, page) -> str:
    # Apps are not served under /p/<id>/ (that route is static-only and would
    # 404) — they run behind their own port/proxy or a tunnel. Link the card to
    # the app's real URL: its tunnel URL, else the dashboard host at the app port.
    if page.type == "app":
        return _app_url(pid, page)
    return f"/p/{pid}/{page.name}/" if page.name else f"/p/{pid}/"


def _app_url(pid: str, page) -> str:
    """The reachable URL for a running app page: its tunnel URL if it has one,
    else the dashboard's own host at the app's port (matches `drop list`).

    Over the public tunnel (external dashboard, OTP owner) an app without a
    tunnel URL has no reachable address — return "" rather than an
    `http://<public-domain>:<port>/` link that is dead, mixed-content-blocked,
    and needlessly exposes the app's internal port."""
    from . import runtime, utils
    rt = runtime.get_runtime(pid)
    if rt.tunnel_url:
        return rt.tunnel_url
    if _request_is_external():
        return ""
    host = request.host.rsplit(":", 1)[0] if request else utils.detect_ip()
    return f"http://{host}:{page.port}/"


def _share_trigger(pid: str) -> str:
    return (f'<button class="ds-share-trigger" type="button" '
            f'data-share-trigger="{html.escape(pid)}" aria-haspopup="menu" '
            f'aria-expanded="false" title="Share" aria-label="Share">{_SHARE_SVG}</button>')


def _download_ctl(pid: str) -> str:
    return (f'<a class="ds-download" href="/_download/{html.escape(pid)}" download '
            f'title="Download" aria-label="Download">{_DOWNLOAD_SVG}</a>')


def _acts(pid: str, is_static: bool) -> str:
    """Page-bar controls: Download (static only), then Share — left to right."""
    dl = _download_ctl(pid) if is_static else ""
    return f'<span class="ds-acts">{dl}{_share_trigger(pid)}</span>'


def _card_ctls(pid: str, downloadable: bool) -> str:
    """Dashboard card/row controls: a trash (delete, confirmed in the JS) on the
    card, plus a three-dots overflow that opens a small menu — Download (when
    downloadable) + Share… — instantly (no fetch); Share… then loads the sharing
    popover. Delete lives on the card trash, not the menu."""
    e = html.escape(pid)
    dl = ' data-dl="1"' if downloadable else ""
    trash = (f'<button class="ds-trash" type="button" data-trash="{e}" '
             f'title="Delete" aria-label="Delete">{_TRASH_SVG}</button>')
    dots = (f'<button class="ds-dots" type="button" data-overflow="{e}"{dl} '
            f'aria-haspopup="menu" aria-expanded="false" title="More" '
            f'aria-label="More">{_DOTS_SVG}</button>')
    return f'<span class="ds-acts">{trash}{dots}</span>'


def _sorted_pages(pages: dict, sort: str) -> dict:
    """Order pages by created_at — newest first (desc) unless sort=='asc'."""
    items = sorted(pages.items(), key=lambda kv: kv[1].created_at, reverse=(sort != "asc"))
    return dict(items)


def _seg_link(active: bool, href: str, text: str) -> str:
    cls = ' class="on"' if active else ""
    return f'<a href="{html.escape(href)}"{cls}>{text}</a>'


def _sort_control(sort: str, view: str | None) -> str:
    """Newest|Oldest segmented control; links preserve the current view."""
    vq = f"view={view}&" if view else ""
    return ('<div class="seg">'
            + _seg_link(sort != "asc", f"?{vq}sort=desc", "Newest")
            + _seg_link(sort == "asc", f"?{vq}sort=asc", "Oldest")
            + "</div>")


def _list_items(pages) -> str:
    items = []
    for pid, page in pages.items():
        label = page.name or pid
        url = _page_url(pid, page)
        desc = page.description or ""
        name_html = (f'<a href="{html.escape(url)}">{html.escape(label)}</a>'
                     if url else f'<span>{html.escape(label)}</span>')
        items.append(
            '<li style="display:flex;align-items:center;justify-content:space-between;gap:1em">'
            f'<span>{name_html}'
            f"{' — ' + html.escape(desc) if desc else ''}</span>"
            f'{_card_ctls(pid, page.type == "static")}'
            "</li>"
        )
    return "<ul>" + "".join(items) + "</ul>"


def _render_gallery(pages, view: str, sort: str = "desc", extra_controls: str = "") -> str:
    """The `/` dashboard with a list/preview toggle. Preview = a grid of cards,
    each a lazy iframe of the real page (so it stays current) under a clickable
    title. Tailnet-only pages embed fine here (dashboard is served on the same
    tailnet origin); over the public tunnel they 404 as usual, so their iframe
    just shows empty — nothing leaks."""
    view = "list" if view == "list" else "preview"
    sort = "asc" if sort == "asc" else "desc"
    def vlink(v, text):
        cls = ' class="on"' if v == view else ""
        return f'<a href="?sort={sort}&view={v}"{cls}>{text}</a>'
    view_ctl = f'<div class="seg">{vlink("preview", "Preview")}{vlink("list", "List")}</div>'
    controls = _sort_control(sort, view) + view_ctl + extra_controls
    if not pages:
        body = "<p>No pages published.</p>"
    elif view == "list":
        body = _list_items(pages)
    else:
        cards = []
        for pid, page in pages.items():
            label = page.name or pid
            url = _page_url(pid, page)
            desc = f'<div class="desc">{html.escape(page.description)}</div>' if page.description else ""
            trigger = _card_ctls(pid, page.type == "static")
            iframe = (f'<iframe src="{html.escape(url)}" loading="lazy" '
                      'sandbox="allow-scripts allow-same-origin" scrolling="no" tabindex="-1"></iframe>')
            if page.type == "app":
                # An app runs on another port (cross-origin, often http) — it can
                # neither be thumbed nor safely iframed from the https dashboard.
                # Show a simple labelled tile that links out, not a broken frame.
                media = '<div class="app-tile" aria-hidden="true">app ↗</div>'
            elif thumbs.thumbable_for_display(page):
                # Static thumbnail; if the render later fails (404 on /_thumb)
                # onerror swaps in the live iframe so no broken image shows.
                media = (f'<img class="thumb-img" src="/_thumb/{html.escape(pid)}" '
                         f'loading="lazy" alt="{html.escape(label)}" '
                         f'data-fallback="{html.escape(iframe, quote=True)}" '
                         'onerror="this.outerHTML=this.dataset.fallback">')
            else:
                media = iframe
            name_html = (f'<a href="{html.escape(url)}">{html.escape(label)}</a>'
                         if url else f'<span>{html.escape(label)}</span>')
            open_html = (f'<a class="open" href="{html.escape(url)}" '
                         f'aria-label="{html.escape(label)}"></a>' if url else "")
            cards.append(
                '<div class="card">'
                '<div class="head" style="display:flex;align-items:flex-start;'
                'justify-content:space-between;gap:.6em">'
                f'<div><div class="name">{name_html}</div>{desc}</div>{trigger}</div>'
                f'<div class="thumb">{media}{open_html}</div>'
                "</div>"
            )
        body = '<div class="grid">' + "".join(cards) + "</div>"
    return _GALLERY_TEMPLATE.format(controls=controls, body=body)


# Inject the drawn icons into the Share-menu asset (sentinels keep the JS a plain
# literal; the SVGs use single-quoted attrs so they sit safely in the JS strings).


def _bar(page_id: str, with_share: bool) -> str:
    """The fixed, unobtrusive top bar: '← drop' (to the dashboard) on the left,
    and — only when management is allowed — a Share trigger on the right (wired
    by _SHARE_ASSET)."""
    home = html.escape(_dashboard_url())
    left = (f'<div class="ds-pill ds-pill-l">'
            f'<a class="ds-home" href="{home}">← drop</a></div>')
    # serve_page is static-only, so the right pill (download + share) appears
    # whenever management is allowed.
    right = (f'<div class="ds-pill ds-pill-r">{_acts(page_id, True)}</div>'
             if with_share else "")
    return f'<div class="ds-float">{left}{right}</div>'


def _inject_back_bar(markup: str, page_id: str, with_share: bool) -> str:
    """Insert the top bar just after <body> (else prepend); append the Share
    asset only when management is allowed. Caller only invokes this for tailnet
    (non-external) HTML requests."""
    import re
    blob = _bar(page_id, with_share) + (_SHARE_ASSET if with_share else "")
    m = re.search(r"<body[^>]*>", markup, re.IGNORECASE)
    return markup[:m.end()] + blob + markup[m.end():] if m else blob + markup


def _dashboard_response():
    """Render (or gate) the dashboard. Shared by `/` and the optional secret
    path.

    Gate model:
      - Over the public tunnel the dashboard is never exposed → 404. (It lists
        every page's name/description, so it stays a tailnet-only surface; the
        secret-path alias is a pure-obscurity extra on top, not the gate.)
      - On the tailnet: if an index password is set it is required (cookie
        login) — the case where someone else has been let into the tailnet;
        with no password the dashboard enumerates freely (your own tailnet).
    """
    if _request_is_external():
        # Over the public tunnel the dashboard is reachable ONLY when the master
        # TOTP is enrolled, and then only behind a code (7-day owner cookie).
        # No OTP → the historical hard 404. Management (/_share) and /_download
        # stay tailnet-only regardless (their own _request_is_external gate), so
        # the external dashboard is strictly read/preview.
        if not otp.is_enabled():
            abort(404)
        if request.method == "POST":
            if not _otp_rate_ok(_client_ip()):
                return make_response(_otp_form("Too many tries. Wait a minute and try again."), 429)
            if not otp.verify(request.form.get("code", "")):
                resp = make_response(_otp_form("That code didn't work. Try again."), 401)
                resp.headers["Cache-Control"] = "no-store"
                return resp
            resp = make_response("", 303)
            resp.headers["Location"] = request.path
            _set_auth_cookie(resp, "drop_otp", otp.cookie_token(otp.read_secret()),
                             config.OTP_COOKIE_TTL_SEC)
            return resp
        if not otp.cookie_ok(request.cookies.get("drop_otp")):
            resp = make_response(_otp_form(), 401)
            resp.headers["Cache-Control"] = "no-store"
            return resp
        # Authed owner over the tunnel: render the dashboard body. (Management
        # and /_download remain tailnet-only via their own external gates.)
        return _dashboard_ok()

    index_hash = _read_index_hash()

    if request.method == "POST":
        if not index_hash:
            abort(404)
        if not _rate_ok(_client_ip(), "__index__"):
            return make_response(_login_form("Too many tries. Wait a minute and try again."), 429)
        if not verify_password(request.form.get("password", ""), index_hash):
            resp = make_response(_login_form("That password didn't work. Try again."), 401)
            resp.headers["Cache-Control"] = "no-store"
            return resp
        resp = make_response("", 303)
        resp.headers["Location"] = request.path
        _set_auth_cookie(resp, "drop_index_auth",
                         sign_cookie("index", index_hash),
                         config.INDEX_COOKIE_TTL_SEC)
        return resp

    if index_hash and not verify_cookie("index", index_hash,
                                        request.cookies.get("drop_index_auth"),
                                        config.INDEX_COOKIE_TTL_SEC):
        resp = make_response(_login_form(), 401)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    return _dashboard_ok()


def _dashboard_ok():
    """Render the dashboard listing/gallery as a 200. Shared by the tailnet path
    and the OTP-authed external path. The Share asset wires each page's Share
    trigger; over the tunnel its management calls still fail closed."""
    sort = "asc" if request.args.get("sort") == "asc" else "desc"
    pages = _sorted_pages(storage.list_pages(), sort)
    # The OTP enroll control is a management surface → tailnet + management only
    # (its /_index-otp calls 404 over the tunnel, so never render it there). It
    # sits inline in the header controls row, beside the sort/view toggles.
    otp_ctl = (_otp_control() if not _request_is_external() and _management_allowed()
               else "")
    if _gallery_enabled():
        body = _render_gallery(pages, request.args.get("view", "preview"), sort,
                               extra_controls=otp_ctl)
    else:
        body = _INDEX_TEMPLATE.format(
            controls=_sort_control(sort, None) + otp_ctl,
            listing=_list_items(pages) if pages else "<p>No pages published.</p>")
    body = body + _SHARE_ASSET
    resp = make_response(body, 200)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _otp_control() -> str:
    """A floating 'External access (OTP)' control for the tailnet dashboard:
    toggle enrollment, reveal the QR + otpauth:// string + secret for 1Password
    / Google Authenticator."""
    on = "1" if otp.is_enabled() else ""
    return (_OTP_CONTROL.replace("__ON__", on)
            .replace("__CONNECT__", html.escape(_otp_connect_url(), quote=True)))




@app.route("/", methods=["GET", "POST"])
def index():
    # A configured secret path moves the dashboard off `/` entirely.
    if _index_segment():
        abort(404)
    return _dashboard_response()


@app.route("/<idx_token>/", methods=["GET", "POST"])
def index_secret(idx_token: str):
    seg = _index_segment()
    if not seg or idx_token != seg:
        abort(404)
    return _dashboard_response()


# ---- Share control (tailnet-only) ----

def _management_allowed() -> bool:
    """Whether this request may use the management surface (the Share control
    and /_share). When an index password gates the dashboard, it must gate these
    too — otherwise a tailnet peer who doesn't have it could still reveal a
    page's password, change its exposure, or delete it via the Share menu. With
    no index password set, management is open on the tailnet (same as the
    dashboard)."""
    h = _read_index_hash()
    if not h:
        return True
    return verify_cookie("index", h, request.cookies.get("drop_index_auth"),
                         config.INDEX_COOKIE_TTL_SEC)


def _external_base() -> str | None:
    """Public cloudflared tunnel base URL (for external shares), or None.
    A managed named tunnel (~/.drop/managed_tunnel, e.g. drop.powrd.cc) wins;
    else reads tunnel.json (drop start) then logs/static.tunnel.log (systemd)."""
    import json
    from .lifecycle.tunnel import _URL_PATTERN
    from . import utils
    managed = utils.managed_tunnel_url()
    if managed:
        return managed
    base = Path(os.environ.get("DROP_HOME") or Path.home() / ".drop")
    tj = base / "tunnel.json"
    if tj.exists():
        try:
            url = json.loads(tj.read_text()).get("url", "").strip()
            if url:
                return url.rstrip("/")
        except (OSError, json.JSONDecodeError):
            pass
    log = base / "logs" / "static.tunnel.log"
    if log.exists():
        try:
            urls = _URL_PATTERN.findall(log.read_text(errors="replace"))
            if urls:
                return urls[-1].rstrip("/")
        except OSError:
            pass
    return None


def _page_suffix(page_id: str, page) -> str:
    return f"/p/{page_id}/{page.name}/" if page.name else f"/p/{page_id}/"


def _page_state(page) -> str:
    """'A' tailnet-only · 'B' password · 'C' public."""
    if page.password_hash:
        return "B"
    if page.is_public:
        return "C"
    return "A"


def _share_info(page_id: str, page) -> dict:
    """State for the Share menu. tailnet_url is built from the current request
    (the endpoint is tailnet-only). external_url/password only when published;
    the raw password is revealed only when stored (legacy rows report
    password_known=false)."""
    suffix = _page_suffix(page_id, page)
    state = _page_state(page)
    info = {
        "state": state,
        "name": page.name or page_id,
        "tailnet_url": request.host_url.rstrip("/") + suffix,
        "password_known": bool(page.password),
    }
    if state in ("B", "C"):
        base = _external_base()
        info["external_url"] = (base + suffix) if base else ""
    if state == "B" and page.password:
        info["password"] = page.password
    return info


def _server_port() -> int:
    base = Path(os.environ.get("DROP_HOME") or Path.home() / ".drop")
    pf = base / "port"
    if pf.exists():
        try:
            return int(pf.read_text().strip())
        except (OSError, ValueError):
            pass
    try:
        return int(os.environ.get("DROP_PORT", "") or config.DEFAULT_SERVER_PORT)
    except ValueError:
        return config.DEFAULT_SERVER_PORT


def _ensure_tunnel() -> str | None:
    """Return the external tunnel base, starting a cloudflared quick-tunnel if
    none is recorded. None if a tunnel can't be made available."""
    base = _external_base()
    if base:
        return base
    from .lifecycle.tunnel import start_tunnel
    home = Path(os.environ.get("DROP_HOME") or Path.home() / ".drop")
    log = home / "logs" / "static.tunnel.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    result = start_tunnel(_server_port(), log)
    return result[0].rstrip("/") if result else None


def _share_response(page_id: str, page):
    resp = make_response(_share_info(page_id, page), 200)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/_index-otp", methods=["POST"])
def index_otp_endpoint():
    """Enrol / disable the master TOTP from the tailnet dashboard. Management
    surface — tailnet-only (404 over the tunnel), gated by the index password
    when one is set."""
    if _request_is_external() or not _management_allowed() or _from_served_page():
        abort(404)
    data = request.get_json(silent=True) or {}
    action = data.get("action", "")
    if action == "off":
        # Disabling must prove ownership with a current code: otherwise JS on a
        # published page (same origin) or the /_og chromium render could silently
        # turn the master TOTP off — and, since confirm_enroll refuses while a
        # secret is active, turning it off is the only way to then re-enroll a
        # hijacker's secret. Gating `off` closes both.
        if otp.is_enabled():
            if not _otp_rate_ok(_client_ip()):
                return make_response({"enabled": True, "error": "rate_limited"}, 429)
            if not otp.verify(data.get("code", "")):
                return make_response({"enabled": True, "error": "bad_code"}, 200)
        otp.disable()
        return make_response({"enabled": False}, 200)
    if action == "begin":
        # Start enrollment: hand back a *pending* secret to scan. OTP is NOT
        # active yet — the owner must confirm a code from their authenticator
        # (guards against enabling with a mis-scanned secret).
        import socket
        secret = otp.begin_enroll()
        uri = otp.provisioning_uri(secret, f"drop ({socket.gethostname()})")
        return make_response({"pending": True, "enabled": False, "secret": secret,
                              "uri": uri, "qr_svg": otp.qr_svg(uri)}, 200)
    if action == "confirm":
        if otp.confirm_enroll(data.get("code", "")):
            return make_response({"enabled": True, "connect_url": _otp_connect_url()}, 200)
        return make_response({"enabled": False, "error": "bad_code"}, 200)
    return make_response({"error": "bad_action"}, 400)


def _otp_connect_url() -> str:
    """Absolute external URL of the dashboard (public tunnel + index path), shown
    after enrollment so the owner has the link to open/share. '' when no tunnel."""
    base = _external_base()
    return (base + _dashboard_url()) if base else ""


@app.route("/_share/<page_id>", methods=["GET", "POST"])
def share_endpoint(page_id: str):
    if _request_is_external() or not _management_allowed() or _from_served_page():
        abort(404)
    page = storage.get_page_exact(page_id)
    if page is None or page.type != "static":
        abort(404)

    if request.method == "GET":
        return _share_response(page_id, page)

    action = (request.get_json(silent=True) or {}).get("action", "")

    if action == "delete":
        storage.remove_page(page_id)
        return make_response({"deleted": True}, 200)

    if action == "unshare":
        page.password_hash = ""
        page.password = ""
        page.is_public = False
        storage.update_page(page)
        return _share_response(page_id, page)

    if action == "rotate_password":
        raw = generate_password(config.STATIC_PASSWORD_LENGTH)
        page.password_hash = hash_password(raw)
        page.password = raw
        page.is_public = False
        storage.update_page(page)
        return _share_response(page_id, page)

    if action in ("publish_password", "enable_password", "publish_public", "make_public"):
        # Exposure actions need a live tunnel; don't mutate state if none.
        if _ensure_tunnel() is None:
            return make_response({"error": "tunnel_unavailable"}, 503)
        if action in ("publish_password", "enable_password"):
            raw = generate_password(config.STATIC_PASSWORD_LENGTH)
            page.password_hash = hash_password(raw)
            page.password = raw
            page.is_public = False
        else:  # publish_public / make_public
            page.password_hash = ""
            page.password = ""
            page.is_public = True
        storage.update_page(page)
        return _share_response(page_id, page)

    return make_response({"error": "unknown_action"}, 400)


# ---- Page serving (auth-form template + fragments live in assets.py) ----


def _auth_form(*, title: str, heading: str, sub: str, field: str,
               error_msg: str = "") -> str:
    err = (f'<p class="err" role="alert">{html.escape(error_msg)}</p>'
           if error_msg else "")
    return (_AUTH_FORM_TMPL
            .replace("__TITLE__", title)
            .replace("__HEADING__", heading)
            .replace("__SUB__", sub)
            .replace("__FIELD__", field)
            .replace("__ERR__", err)
            .replace("__KEY_SVG__", _KEY_SVG))


def _login_form(error_msg: str = "", *, with_otp: bool = False) -> str:
    parts = [_PW_INPUT] + ([_OTP_EXTRA] if with_otp else []) + [_VIEW_BTN]
    return _auth_form(title="password", heading="Password required",
                      sub="This drop is password-protected.",
                      field="\n".join(parts), error_msg=error_msg)


def _otp_form(error_msg: str = "") -> str:
    return _auth_form(title="code", heading="Enter your code",
                      sub="Open your authenticator and enter the 6-digit code.",
                      field="\n".join([_CODE_INPUT, _CONTINUE_BTN]),
                      error_msg=error_msg)


def _abort_if_tunnel_hidden(page) -> None:
    """A tailnet-only page (no password, not public) is confined to the tailnet:
    a request over the public tunnel gets a plain 404 — we don't even reveal the
    page exists."""
    if _request_is_external() and _is_tailnet_only(page):
        abort(404)


def _gate_page(page, page_id: str):
    """The one read-access gate for serving a page (serve_page + download_page).
    Returns a Response to send back (404 raised, or the login form) when access
    is refused, or None when the request may proceed.

    The page password guards the PUBLIC tunnel only — on the trusted tailnet
    (no CF-* headers) the page opens without it (tailnet membership is the
    owner's authorization). Over the tunnel it opens with either the page's own
    password cookie OR the master-TOTP owner cookie (a valid code = "I'm the
    owner", opens any shared page)."""
    _abort_if_tunnel_hidden(page)
    if page.password_hash and _request_is_external():
        if (not verify_cookie("page", f"{page_id}:{page.password_hash}",
                              request.cookies.get(f"drop_auth_{page_id}"),
                              config.PAGE_COOKIE_TTL_SEC)
                and not otp.cookie_ok(request.cookies.get("drop_otp"))):
            # 401, not 200: an unauthenticated GET must not look "healthy" to
            # uptime monitors / CDNs, and the login form must never be cached in
            # place of the real content. No WWW-Authenticate header (the gate is
            # cookie-based, not HTTP Basic).
            resp = make_response(_login_form(with_otp=otp.is_enabled()), 401)
            resp.headers["Cache-Control"] = "no-store"
            return resp
    return None


@app.after_request
def _vary_on_ua(resp):
    """A public page answers a crawler with the og card and a human with the
    content, so caches must key it on User-Agent."""
    if g.get("unfurl_vary"):
        resp.vary.add("User-Agent")
    return resp


@app.route("/p/<page_id>/", defaults={"filepath": ""})
@app.route("/p/<page_id>/<path:filepath>")
def serve_page(page_id: str, filepath: str):
    page = storage.get_page_exact(page_id)
    if page is None or page.type != "static":
        abort(404)

    # Unfurl: a public page (state C) fetched over the tunnel records its UA in
    # the tuning tally; a known link-preview crawler gets the og card instead of
    # the content. Everyone else falls through unchanged (humans get the bytes).
    # Only the page root becomes the card: a folder page's sub-assets (its own
    # images, CSS — e.g. fetched by slack-imgproxy) are served as real bytes.
    if _request_is_external() and _page_state(page) == "C":
        g.unfurl_vary = True  # the response depends on the UA (card vs content)
        ua = request.headers.get("User-Agent", "")
        is_bot = unfurl.is_crawler(ua)
        unfurl.record_ua(ua, is_bot)
        at_root = filepath.rstrip("/") in ("", page.name)
        if is_bot and at_root:
            resp = make_response(_og_document(page_id, page), 200)
            resp.headers["Content-Type"] = "text/html; charset=utf-8"
            # private: a shared cache (CF cache-everything, a proxy) must never
            # hand this card to a human in place of the content.
            resp.headers["Cache-Control"] = "private, max-age=300"
            resp.headers["Vary"] = "User-Agent"
            return resp

    # Read-access gate (tailnet-only 404 + password/OTP login over the tunnel),
    # shared with download_page.
    gate = _gate_page(page, page_id)
    if gate is not None:
        return gate

    # Slug in URL: /p/<id>/<name>/file → strip the leading <name>/
    if page.name and filepath.startswith(page.name + "/"):
        filepath = filepath[len(page.name) + 1:]
    elif page.name and filepath == page.name:
        filepath = ""

    # Resolve content
    if page.source.is_dir():
        m = load_manifest(page.source)
        if m is None:
            abort(404)
        # Default to index.html on root
        target_rel = filepath or "index.html"
        target = safe_path(page.source, target_rel, manifest=m)
    else:
        # Single file: ignore filepath
        target = safe_path(page.source.parent, page.source.name)

    if target is None or not target.exists() or not target.is_file():
        abort(404)

    # Markdown: render to a themed HTML page (view renders; /_download stays raw).
    # Rendering happens for tailnet and external alike; only the back bar is
    # suppressed over the tunnel (and when the page opts out), as for HTML.
    if target.suffix.lower() in (".md", ".markdown"):
        try:
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            abort(404)
        doc = _markdown_page(text, page.name or target.stem)
        if (getattr(page, "back_bar", True) and not _request_is_external()
                and not request.args.get("_render")):
            doc = _inject_back_bar(doc, page_id, _management_allowed())
        resp = make_response(doc, 200)
        resp.headers["Content-Type"] = "text/html; charset=utf-8"
        return resp

    mime, _ = mimetypes.guess_type(target.name)
    mime = mime or "application/octet-stream"
    # Per-page back bar (default on): inject a '← drop' nav bar into HTML
    # documents so each page can navigate back to the dashboard. Toggle per page
    # with `drop add --no-back-bar` / `drop update <id> --no-back-bar`. HTML
    # only; other content types stream as-is. Never injected over the public
    # tunnel: externally the dashboard is 404, so the bar would be a dead link
    # that also hints the private dashboard exists — a shared-out page stays
    # clean.
    if (getattr(page, "back_bar", True) and mime == "text/html"
            and not _request_is_external() and not request.args.get("_render")):
        try:
            markup = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            abort(404)
        resp = make_response(_inject_back_bar(markup, page_id, _management_allowed()), 200)
        resp.headers["Content-Type"] = "text/html; charset=utf-8"
        return resp

    # Non-HTML single-file view on the tailnet: wrap the file in a thin shell so
    # the floating pills appear on PDFs, images and other files too — not just
    # HTML. The shell's <iframe>/<img> loads the raw bytes at ?raw=1 (Range
    # preserved), and /_download still serves the real file. Streamed as-is when:
    # raw=1 (the embed itself), over the public tunnel, the page opts out, or the
    # target is a folder sub-asset (fetched by that page's own HTML, not a view).
    if (not request.args.get("raw") and getattr(page, "back_bar", True)
            and mime != "text/html" and not _request_is_external()
            and page.source.is_file()):
        shell = _view_shell(page_id, request.path + "?raw=1", mime,
                            page.name or target.stem, _management_allowed())
        resp = make_response(shell, 200)
        resp.headers["Content-Type"] = "text/html; charset=utf-8"
        return resp
    return send_file(str(target), mimetype=mime)


class _ZipSink:
    """A write-only, non-seekable sink zipfile streams into. It exposes no
    tell()/seek(), so ZipFile wraps it in its _Tellable shim, tracks the offset
    itself and emits data descriptors — i.e. it never seeks back to patch local
    headers, which is what lets us drain and yield bytes as they're produced."""
    def __init__(self) -> None:
        self._buf = bytearray()

    def write(self, data) -> int:
        self._buf += data
        return len(data)

    def flush(self) -> None:
        pass

    def take(self) -> bytes:
        data = bytes(self._buf)
        del self._buf[:]
        return data


def _iter_zip(page):
    """Stream a folder page's published files as a zip, chunk by chunk, so a
    large (or --public) folder never buffers the whole archive in memory —
    bounding the per-request footprint regardless of folder size or hit rate."""
    m = load_manifest(page.source)
    sink = _ZipSink()
    with zipfile.ZipFile(sink, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in iter_published(page.source):
            target = safe_path(page.source, rel, manifest=m)
            if target is not None and target.is_file():
                zf.write(target, arcname=rel)
            chunk = sink.take()
            if chunk:
                yield chunk
    tail = sink.take()  # central directory, written on ZipFile.close()
    if tail:
        yield tail


def _zip_disposition(name: str) -> str:
    """A latin-1-safe Content-Disposition for a zip download. Werkzeug encodes
    header values as latin-1 at socket write, so a raw non-ascii name would 500;
    we give an ascii fallback plus the RFC 5987 extended name (pct-encoded, all
    ascii)."""
    from urllib.parse import quote
    ascii_name = name.encode("ascii", "replace").decode("ascii")
    # Strip quotes and control chars from the quoted-string fallback so a name
    # containing a " can't break the header (filename="a"b.zip"); the RFC 5987
    # filename* carries the exact name and is already pct-encoded/clean.
    ascii_name = "".join(c for c in ascii_name if c.isprintable() and c != '"') or "download.zip"
    return (f'attachment; filename="{ascii_name}"; '
            f"filename*=UTF-8''{quote(name)}")


@app.route("/_download/<page_id>")
def download_page(page_id: str):
    """Download a page's bytes: a single file as an attachment, a folder as a
    .zip. Same access gate as serve_page; apps have no download (404)."""
    page = storage.get_page_exact(page_id)
    if page is None or page.type != "static":
        abort(404)
    # Same read-access gate as serve_page.
    gate = _gate_page(page, page_id)
    if gate is not None:
        return gate
    src = page.source
    if src.is_dir():
        # Stream the zip (see _iter_zip) so a big/public folder can't balloon
        # memory. Content-Disposition built latin-1-safe (see _zip_disposition).
        resp = Response(stream_with_context(_iter_zip(page)), mimetype="application/zip")
        resp.headers["Content-Disposition"] = _zip_disposition(f"{page.name or page_id}.zip")
        return resp
    if not src.is_file():
        abort(404)
    return send_file(str(src), as_attachment=True, download_name=src.name)


@app.route("/_thumb/<page_id>")
def thumb(page_id: str):
    """A cached PNG preview of a page for the gallery. Dashboard-equivalent gate:
    a tailnet-only page's thumb must never reach an unauthed tunnel request, so
    over the tunnel only the OTP owner is served. Renders on demand (image/PDF
    via PyMuPDF; HTML via the optional browser), caches, and 404s when a thumb
    can't be produced (the gallery then shows the live iframe)."""
    if _request_is_external() and not otp.cookie_ok(request.cookies.get("drop_otp")):
        abort(404)
    page = storage.get_page_exact(page_id)
    if page is None:
        abort(404)
    t = thumbs.thumb_path(page.page_id)  # resolved id, not the raw URL token
    # Render a fresh thumb when we can, single-flight + non-blocking (shared guard
    # with /_og) so a gallery full of cards can't pile chromium renders onto the
    # worker threads. Otherwise fall through to a cached PNG if one exists (a thumb
    # built earlier survives the browser vanishing — disk-cleanup wipes the
    # Playwright cache but ~/.drop/thumbs stays). 404 only when neither; the gallery
    # then shows the live iframe.
    _ensure_thumb(page)
    if not t.exists():
        abort(404)
    resp = send_file(str(t), mimetype="image/png")
    resp.headers["Cache-Control"] = "max-age=60"
    resp.set_etag(str(int(t.stat().st_mtime)))
    return resp


def _public_base() -> str:
    """Absolute https base for public (unfurl) URLs: the managed/quick tunnel
    base, else the request host. Always https — behind cloudflared Flask sees
    plain http, but the public edge is TLS-only."""
    base = _external_base() or ("https://" + request.host)
    if base.startswith("http://"):
        base = "https://" + base[len("http://"):]
    return base.rstrip("/")


def _og_thumb_available(page) -> bool:
    """A preview image can be served for the page (renderable now, or cached)."""
    return thumbs.thumbable_for_display(page)


def _og_document(page_id: str, page) -> str:
    """The link-preview card (og:* + twitter:*) for a public page."""
    base = _public_base()
    esc = html.escape
    image_meta = ""
    if _og_thumb_available(page):
        image_meta = _OG_IMAGE_META.format(image=esc(f"{base}/_og/{page.page_id}.png"))
    return _OG_PAGE.format(
        title=esc(page.name or page.page_id),
        description=esc(page.description or "Shared with drop"),
        url=esc(base + _page_suffix(page.page_id, page)),
        image_meta=image_meta,
        twitter_card="summary_large_image" if image_meta else "summary",
    )


# /_og is unauthenticated, so its on-demand render must not be a lever for the
# internet: one render at a time across all pages, a request never parks behind
# a running render (it gets the cached PNG or a 404), and a failed render is not
# retried for _OG_RETRY_SEC (else every hit would relaunch chromium).
_og_render_lock = threading.Lock()
_og_failed: dict[str, float] = {}
_OG_RETRY_SEC = 600.0
_OG_FAILED_MAX = 1024  # hard cap so churn of transient pages can't leak memory


def _og_mark_failed(pid: str, now: float) -> None:
    """Record a failed render for `pid`, keeping the negative cache bounded:
    drop entries past the retry window (dead weight — the guard no longer blocks
    on them), then hard-cap by evicting the oldest. Called under the render
    lock, so no concurrent mutation."""
    for k in [k for k, t in _og_failed.items() if now - t >= _OG_RETRY_SEC]:
        _og_failed.pop(k, None)
    if len(_og_failed) >= _OG_FAILED_MAX:
        for k in sorted(_og_failed, key=_og_failed.get)[
                :len(_og_failed) - _OG_FAILED_MAX + 1]:
            _og_failed.pop(k, None)
    _og_failed[pid] = now


def _ensure_thumb(page) -> None:
    """Render a page's thumbnail on demand, single-flight and non-blocking.

    Shared by /_og (public) and /_thumb (gallery). A request never parks behind
    a running chromium render — if the lock is held it returns at once and the
    caller serves a cached PNG or 404s (the gallery then shows the live iframe).
    One render at a time across all pages, and a failed render is not retried for
    _OG_RETRY_SEC — so a burst of gallery cards (or internet hits on /_og) can't
    pile renders up on waitress's worker threads."""
    pid = page.page_id
    if thumbs.is_fresh(page) or not thumbs.can_thumb(page):
        return
    if time.monotonic() - _og_failed.get(pid, float("-inf")) < _OG_RETRY_SEC:
        return
    if not _og_render_lock.acquire(blocking=False):
        return
    try:
        if thumbs.is_fresh(page):  # rendered by the request we raced
            return
        if thumbs.render(page, f"http://127.0.0.1:{_server_port()}") is None:
            _og_mark_failed(pid, time.monotonic())
        else:
            _og_failed.pop(pid, None)
    finally:
        _og_render_lock.release()


@app.route("/_og/<page_id>.png")
def og_image(page_id: str):
    """Public preview image for link-preview cards. Unlike /_thumb there is no
    OTP gate — but it serves ONLY public (state C) static pages; any other page
    404s on tailnet and tunnel alike, so a private page's thumb never leaks."""
    page = storage.get_page_exact(page_id)
    if page is None or page.type != "static" or _page_state(page) != "C":
        abort(404)
    t = thumbs.thumb_path(page.page_id)
    _ensure_thumb(page)
    if not t.exists():
        abort(404)
    resp = send_file(str(t), mimetype="image/png")
    resp.headers["Cache-Control"] = "public, max-age=60"
    resp.set_etag(str(int(t.stat().st_mtime)))
    return resp


@app.route("/p/<page_id>/", methods=["POST"], defaults={"filepath": ""})
@app.route("/p/<page_id>/<path:filepath>", methods=["POST"])
def auth_page(page_id: str, filepath: str):
    page = storage.get_page_exact(page_id)
    if page is None or page.type != "static":
        abort(404)

    # Same tailnet-only gate as the GET path (never accept a login attempt for a
    # tailnet-only page over the tunnel).
    _abort_if_tunnel_hidden(page)

    if not _rate_ok(_client_ip(), page_id):
        return make_response(_login_form("Too many tries. Wait a minute and try again.",
                                         with_otp=otp.is_enabled()), 429)

    password = request.form.get("password", "")
    if verify_password(password, page.password_hash):
        # Success — set the page cookie and redirect to GET.
        resp = make_response("", 303)
        resp.headers["Location"] = request.path
        _set_auth_cookie(resp, f"drop_auth_{page_id}",
                         sign_cookie("page", f"{page_id}:{page.password_hash}"),
                         config.PAGE_COOKIE_TTL_SEC)
        return resp

    # Owner-bypass: when the master TOTP is enrolled, a valid code opens the
    # page and sets the 7-day owner cookie (the same cookie used everywhere).
    # The code may come from the dedicated field or be typed into the password
    # box — but only treat an all-digits password as a code, so a wrong textual
    # password never burns the shared OTP budget.
    code = request.form.get("code", "").strip()
    if not code and password.strip().isdigit():
        code = password.strip()
    if otp.is_enabled() and code:
        # Master-code guesses share one bucket across all pages (key __otp__),
        # so the brute-force budget doesn't scale with the number of page IDs.
        if not _otp_rate_ok(_client_ip()):
            return make_response(_login_form("Too many tries. Wait a minute and try again.",
                                             with_otp=True), 429)
        if otp.verify(code):
            resp = make_response("", 303)
            resp.headers["Location"] = request.path
            _set_auth_cookie(resp, "drop_otp", otp.cookie_token(otp.read_secret()),
                             config.OTP_COOKIE_TTL_SEC)
            return resp

    return make_response(_login_form("That password didn't work. Try again.",
                                     with_otp=otp.is_enabled()), 401)


# ---- Entry point used by lifecycle/server.py ----

def run_server(port: int | None = None, host: str | None = None) -> None:
    import os
    if port is None:
        port = int(os.environ.get("DROP_PORT", "8080"))
    if host is None:
        # Bind loopback by default: access is via tailscale-serve / cloudflared,
        # both of which connect over 127.0.0.1. Binding 0.0.0.0 would put the
        # server directly on the public internet. Override with DROP_HOST if
        # you truly need a wider bind.
        host = os.environ.get("DROP_HOST", "127.0.0.1")
    # Serve via waitress (a production WSGI server) rather than Flask's built-in
    # dev server: the dev server is single-threaded and can hang on one slow
    # request, which stalls every other request and makes the Cloudflare tunnel
    # return 502. waitress is multi-threaded and robust, and pure-Python so it
    # works the same under systemd (Linux) and launchd (macOS).
    from waitress import serve
    serve(app, host=host, port=port, threads=8)
