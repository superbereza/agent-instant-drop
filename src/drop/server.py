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
import zipfile
from pathlib import Path

import markdown
from flask import Flask, Response, abort, make_response, request, send_file

from . import config, storage, otp
from .auth import RateLimiter, verify_password, hash_password, generate_password
from .manifest import iter_published, load_manifest, safe_path


app = Flask(__name__)

# Two limiters guard every password endpoint:
#   _ip_limiter     — per (remote_addr, page): stops a single host hammering.
#   _global_limiter — per page regardless of IP: the real brute-force cap. It
#                     matters because all tunnel/tailscale traffic arrives as
#                     127.0.0.1, and because the source IP must never be taken
#                     from a client-controlled header (X-Forwarded-For spoofing).
_ip_limiter = RateLimiter(max_attempts=config.RL_PER_IP_MAX, window_sec=config.RL_WINDOW_SEC)
_global_limiter = RateLimiter(max_attempts=config.RL_GLOBAL_MAX, window_sec=config.RL_WINDOW_SEC)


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


# ---- Index ----

_INDEX_TEMPLATE = """\
<!doctype html>
<html><head><meta charset="utf-8"><title>drop</title>
<style>html{{color-scheme:light dark}}
 body{{font-family:system-ui;padding:2em;background:Canvas;color:CanvasText}}a{{color:CanvasText}}
 .dhd{{display:flex;align-items:center;justify-content:space-between;gap:1em;margin:0 0 1em}}
 .dhd h1{{margin:0}}
 .seg{{display:inline-flex;background:color-mix(in srgb, CanvasText 8%, transparent);border-radius:8px;padding:2px}}
 .seg a{{text-decoration:none;font-size:12.5px;padding:3px 11px;border-radius:6px;color:color-mix(in srgb, CanvasText 62%, transparent)}}
 .seg a.on{{background:Canvas;color:CanvasText;box-shadow:0 1px 2px rgba(0,0,0,.14)}}
</style>
</head><body>
<div class="dhd"><h1>drop</h1><div class="controls">{controls}</div></div>
{listing}
</body></html>
"""

_GALLERY_TEMPLATE = """\
<!doctype html>
<html><head><meta charset="utf-8"><title>drop</title>
<style>
 html{{color-scheme:light dark}}
 body{{font-family:system-ui;margin:0;padding:1.5em 2em;background:Canvas;color:CanvasText}}
 a{{color:CanvasText}}
 h1{{margin:0}}
 .dhd{{display:flex;align-items:center;justify-content:space-between;gap:1em;margin:0 0 1.2em}}
 .controls{{display:flex;gap:8px}}
 .seg{{display:inline-flex;background:color-mix(in srgb, CanvasText 8%, transparent);border-radius:8px;padding:2px}}
 .seg a{{text-decoration:none;font-size:12.5px;padding:3px 11px;border-radius:6px;color:color-mix(in srgb, CanvasText 62%, transparent)}}
 .seg a.on{{background:Canvas;color:CanvasText;box-shadow:0 1px 2px rgba(0,0,0,.14)}}
 ul{{line-height:1.7}}
 .grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:1.2em}}
 .card{{border:1px solid color-mix(in srgb, CanvasText 16%, transparent);border-radius:10px;overflow:hidden;background:Canvas}}
 .card .head{{padding:.6em .8em;border-bottom:1px solid color-mix(in srgb, CanvasText 11%, transparent)}}
 .card .head .name{{font-weight:600}}
 .card .head .desc{{color:color-mix(in srgb, CanvasText 55%, transparent);font-size:.88em}}
 .thumb{{position:relative;height:220px;background:color-mix(in srgb, CanvasText 5%, transparent)}}
 .thumb iframe{{position:absolute;top:0;left:0;width:200%;height:440px;border:0;
   transform:scale(.5);transform-origin:0 0;background:Canvas}}
 .thumb a.open{{position:absolute;inset:0;z-index:2}}
</style>
</head><body>
<div class="dhd"><h1>drop</h1><div class="controls">{controls}</div></div>
{body}
</body></html>
"""


_MD_TEMPLATE = """\
<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
 html{{color-scheme:light dark}}
 body{{background:Canvas;color:CanvasText;
   font:16px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif;
   max-width:48rem;margin:0 auto;padding:3.4rem 1.2rem}}
 .md{{word-wrap:break-word}}
 .md a{{color:#0969da}}
 @media (prefers-color-scheme:dark){{.md a{{color:#4493f8}}}}
 .md h1,.md h2,.md h3,.md h4{{margin:1.4em 0 .6em;line-height:1.25}}
 .md h1,.md h2{{border-bottom:1px solid color-mix(in srgb, CanvasText 14%, transparent);padding-bottom:.3em}}
 .md p,.md ul,.md ol,.md blockquote,.md table,.md pre{{margin:0 0 1em}}
 .md img{{max-width:100%}}
 .md code{{font:0.88em ui-monospace,"SF Mono",Menlo,monospace;
   background:color-mix(in srgb, CanvasText 7%, transparent);padding:.15em .35em;border-radius:5px}}
 .md pre{{background:color-mix(in srgb, CanvasText 6%, transparent);padding:1em;border-radius:8px;overflow:auto}}
 .md pre code{{background:none;padding:0}}
 .md blockquote{{margin-left:0;padding:.2em 1em;
   border-left:3px solid color-mix(in srgb, CanvasText 20%, transparent);
   color:color-mix(in srgb, CanvasText 70%, transparent)}}
 .md table{{border-collapse:collapse}}
 .md th,.md td{{border:1px solid color-mix(in srgb, CanvasText 16%, transparent);padding:.4em .7em}}
 .md hr{{border:0;border-top:1px solid color-mix(in srgb, CanvasText 14%, transparent);margin:1.6em 0}}
</style>
</head><body>
<article class="md">
{body}
</article>
</body></html>
"""


def _markdown_page(text: str, title: str) -> str:
    """Render markdown `text` into a themed (light/dark, system-color) HTML doc."""
    body = markdown.markdown(text, extensions=["extra", "sane_lists"])
    return _MD_TEMPLATE.format(title=html.escape(title), body=body)


_VIEW_SHELL_TMPL = """\
<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
 html,body{{margin:0;height:100%;background:Canvas}}
 .ds-view{{position:fixed;inset:0;width:100vw;height:100vh;border:0;display:block}}
 img.ds-view{{object-fit:contain;background:Canvas}}
</style>
</head><body>
{inner}
</body></html>
"""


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
    return f"/p/{pid}/{page.name}/" if page.name else f"/p/{pid}/"


_SHARE_SVG = (
    "<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.7' "
    "stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M12 15V4'/><path d='M8.5 7.5 12 4l3.5 3.5'/>"
    "<path d='M6 11v8a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1v-8'/></svg>"
)
_DOWNLOAD_SVG = (
    "<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.7' "
    "stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M12 4v11'/><path d='M8.5 11.5 12 15l3.5-3.5'/><path d='M5 20h14'/></svg>"
)
# Icons below use SINGLE-quoted attributes so the same markup is safe inside both
# Python f-strings and JS double-quoted string literals (the Share menu embeds them).
_TRASH_SVG = (
    "<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.7' "
    "stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M4 7h16'/><path d='M10 11v6'/><path d='M14 11v6'/>"
    "<path d='M6 7l1 13a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1l1-13'/><path d='M9 7V4h6v3'/></svg>"
)
_KEY_SVG = (
    "<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.7' "
    "stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='8' cy='15' r='4.2'/><path d='M11 12 20 3'/><path d='M16.5 6.5 19 9'/>"
    "<path d='M14.5 8.5 16.5 10.5'/></svg>"
)
_LOCK_SVG = (
    "<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.7' "
    "stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<rect x='5' y='11' width='14' height='9' rx='2'/><path d='M8 11V8a4 4 0 0 1 8 0v3'/></svg>"
)
_GLOBE_SVG = (
    "<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.7' "
    "stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='12' cy='12' r='8.5'/><path d='M3.5 12h17'/>"
    "<path d='M12 3.5c2.6 2.6 2.6 14.4 0 17c-2.6-2.6-2.6-14.4 0-17z'/></svg>"
)
_DOTS_SVG = (
    "<svg viewBox='0 0 24 24' fill='currentColor' stroke='none' aria-hidden='true'>"
    "<circle cx='5' cy='12' r='1.5'/><circle cx='12' cy='12' r='1.5'/>"
    "<circle cx='19' cy='12' r='1.5'/></svg>"
)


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
        items.append(
            '<li style="display:flex;align-items:center;justify-content:space-between;gap:1em">'
            f'<span><a href="{html.escape(url)}">{html.escape(label)}</a>'
            f"{' — ' + html.escape(desc) if desc else ''}</span>"
            f'{_card_ctls(pid, page.type == "static")}'
            "</li>"
        )
    return "<ul>" + "".join(items) + "</ul>"


def _render_gallery(pages, view: str, sort: str = "desc") -> str:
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
    controls = _sort_control(sort, view) + view_ctl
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
            cards.append(
                '<div class="card">'
                '<div class="head" style="display:flex;align-items:flex-start;'
                'justify-content:space-between;gap:.6em">'
                f'<div><div class="name"><a href="{html.escape(url)}">'
                f'{html.escape(label)}</a></div>{desc}</div>{trigger}</div>'
                f'<div class="thumb"><iframe src="{html.escape(url)}" loading="lazy" '
                'sandbox="allow-scripts allow-same-origin" scrolling="no" tabindex="-1"></iframe>'
                f'<a class="open" href="{html.escape(url)}" aria-label="{html.escape(label)}"></a></div>'
                "</div>"
            )
        body = '<div class="grid">' + "".join(cards) + "</div>"
    return _GALLERY_TEMPLATE.format(controls=controls, body=body)


_SHARE_ASSET = r'''<!--drop-share-asset-->
<style>
 /* --ds-ink / --ds-bg default to the browser theme (system colors); the init
    JS overrides them on <html> to the host page's sampled bg + a contrasting
    ink (#000/#fff) when the page has a solid background. */
 /* Two floating oval pills (not a full-width plank): a '← drop' pill top-left
    and a download+share bubble top-right. Each is fixed to its own corner. */
 /* Both pills share one fixed height (box-sizing + centered content) so the
    text pill and the icon-button pill line up; a light, tight shadow. */
 .ds-pill{position:fixed;top:12px;z-index:2147483646;display:inline-flex;
   align-items:center;gap:2px;height:36px;box-sizing:border-box;padding:0 6px;border-radius:999px;
   font:13.5px/1.4 -apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,sans-serif;
   background:color-mix(in srgb, var(--ds-bg,Canvas) 80%, transparent);
   -webkit-backdrop-filter:saturate(180%) blur(14px);backdrop-filter:saturate(180%) blur(14px);
   border:0.5px solid color-mix(in srgb, var(--ds-ink,CanvasText) 16%, transparent);
   box-shadow:0 1px 5px rgba(0,0,0,.08);color:var(--ds-ink,CanvasText)}
 .ds-pill-l{left:12px;padding:0 15px}
 .ds-pill-r{right:12px}
 @supports not (background: color-mix(in srgb, red 50%, transparent)){
   .ds-pill{background:rgba(245,245,247,.92)}}
 .ds-pill a.ds-home{color:color-mix(in srgb, var(--ds-ink,CanvasText) 72%, transparent);
   text-decoration:none;font-weight:500}
 .ds-pill a.ds-home:hover{color:var(--ds-ink,CanvasText)}
 .ds-acts{display:inline-flex;align-items:center;gap:2px}
 .ds-share-trigger,.ds-download,.ds-trash,.ds-dots{display:inline-flex;align-items:center;justify-content:center;
   width:30px;height:30px;padding:0;border-radius:8px;cursor:pointer;background:transparent;
   border:0;text-decoration:none;color:color-mix(in srgb, var(--ds-ink,CanvasText) 60%, transparent)}
 .ds-share-trigger svg,.ds-download svg,.ds-trash svg,.ds-dots svg{width:17px;height:17px}
 .ds-share-trigger:hover,.ds-download:hover,.ds-trash:hover,.ds-dots:hover{color:var(--ds-ink,CanvasText);background:color-mix(in srgb, var(--ds-ink,CanvasText) 8%, transparent)}
 .ds-trash.ds-armed{color:#d6362c;background:color-mix(in srgb,#d6362c 12%,transparent)}
 @media (prefers-color-scheme:dark){.ds-trash.ds-armed{color:#ff5248;background:color-mix(in srgb,#ff5248 15%,transparent)}}
 .ds-pop{position:fixed;z-index:2147483647;width:248px;
   font:13.5px/1.45 -apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,sans-serif;
   color:var(--ds-ink,CanvasText);background:color-mix(in srgb, var(--ds-bg,Canvas) 90%, transparent);
   -webkit-backdrop-filter:saturate(180%) blur(20px);backdrop-filter:saturate(180%) blur(20px);
   border:0.5px solid color-mix(in srgb, var(--ds-ink,CanvasText) 16%, transparent);border-radius:12px;
   box-shadow:0 10px 34px rgba(0,0,0,.22);padding:5px;overflow:hidden}
 @supports not (background: color-mix(in srgb, red 50%, transparent)){
   .ds-pop{background:var(--ds-bg,Canvas)}}
 .ds-head{padding:6px 8px 8px}
 .ds-name{font-weight:600;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
 .ds-state{display:flex;align-items:center;gap:5px;margin-top:2px;
   color:color-mix(in srgb, var(--ds-ink,CanvasText) 55%, transparent);font-size:12px}
 .ds-state svg{width:13px;height:13px;flex:none}
 .ds-state.ds-warn{color:#d6362c}
 @media (prefers-color-scheme:dark){.ds-state.ds-warn{color:#ff6a60}}
 .ds-sep{height:0.5px;background:color-mix(in srgb, var(--ds-ink,CanvasText) 14%, transparent);margin:4px 0}
 .ds-row{display:flex;align-items:center;gap:9px;width:100%;text-align:left;
   background:transparent;border:0;cursor:pointer;color:inherit;font:inherit;
   padding:7px 8px;border-radius:7px}
 .ds-row:hover{background:color-mix(in srgb, var(--ds-ink,CanvasText) 9%, transparent)}
 .ds-row .ds-t{flex:1;min-width:0}
 .ds-row .ds-ic{flex:none;display:inline-flex;align-items:center;color:color-mix(in srgb, var(--ds-ink,CanvasText) 60%, transparent)}
 .ds-row .ds-ic svg{width:16px;height:16px}
 .ds-row .ds-lbl{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
 .ds-row .ds-sub{display:block;font-size:11px;color:color-mix(in srgb, var(--ds-ink,CanvasText) 50%, transparent)}
 .ds-row.ds-primary .ds-lbl{color:#0a74e6}
 @media (prefers-color-scheme:dark){.ds-row.ds-primary .ds-lbl{color:#4a9bff}}
 .ds-row.ds-danger .ds-lbl{color:#d6362c}
 @media (prefers-color-scheme:dark){.ds-row.ds-danger .ds-lbl{color:#ff5248}}
 .ds-mono{font:12px/1.3 ui-monospace,"SF Mono",Menlo,monospace;
   white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
 .ds-copy{flex:none;color:color-mix(in srgb, var(--ds-ink,CanvasText) 45%, transparent);font-size:14px}
 .ds-toast{position:fixed;left:50%;bottom:28px;transform:translateX(-50%);
   background:color-mix(in srgb, var(--ds-ink,CanvasText) 86%, transparent);color:var(--ds-bg,Canvas);
   padding:7px 14px;border-radius:9px;font:13px -apple-system,system-ui,sans-serif;
   z-index:2147483647;opacity:0;transition:opacity .15s;pointer-events:none}
 .ds-toast.ds-show{opacity:1}
</style>
<script>
(function(){
  if(window.__dropShareInit)return; window.__dropShareInit=1;
  // Theme: sample the host page's solid background and pick a contrasting ink
  // (#000/#fff). Leaves the vars unset — falling back to the browser theme —
  // when the page has no solid background (transparent / image / gradient).
  function dsLum(r,g,b){var a=[r,g,b].map(function(v){v/=255;return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4);});return 0.2126*a[0]+0.7152*a[1]+0.0722*a[2];}
  function dsContrast(a,b){return (Math.max(a,b)+0.05)/(Math.min(a,b)+0.05);}
  function dsParse(s){var m=s&&s.match(/rgba?\(([^)]+)\)/);if(!m)return null;var p=m[1].split(",").map(parseFloat);if(p.length>=4&&p[3]===0)return null;return [p[0],p[1],p[2]];}
  function dsSolidBg(){for(var el=document.body;el;el=el.parentElement){var c=dsParse(getComputedStyle(el).backgroundColor);if(c)return c;}return null;}
  function dsApplyTheme(){var c=dsSolidBg();if(!c)return;var L=dsLum(c[0],c[1],c[2]);var ink=dsContrast(L,0)>=dsContrast(L,1)?"#000":"#fff";var de=document.documentElement;de.style.setProperty("--ds-ink",ink);de.style.setProperty("--ds-bg","rgb("+c[0]+","+c[1]+","+c[2]+")");}
  dsApplyTheme();
  function esc(s){return String(s==null?"":s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/"/g,"&quot;");}
  var toastEl=null,tT=null;
  function toast(m){if(!toastEl){toastEl=document.createElement("div");toastEl.className="ds-toast";document.body.appendChild(toastEl);}toastEl.textContent=m;toastEl.classList.add("ds-show");clearTimeout(tT);tT=setTimeout(function(){toastEl.classList.remove("ds-show");},1500);}
  function copy(v){try{navigator.clipboard&&navigator.clipboard.writeText(v);}catch(e){} toast("Copied");}
  var CHIP={A:["__LOCK_SVG__","Tailnet only",""],B:["__KEY_SVG__","Password-protected",""],C:["__GLOBE_SVG__","Public on the internet","ds-warn"]};
  // Icons as double-quoted JS strings — the SVG markup uses single-quoted attrs,
  // so it must NOT be inlined into a single-quoted string literal (it would end
  // the string early). Concatenate these vars instead.
  var DL_ICON="__DL_ICON__",SHARE_ICON="__SHARE_ICON__";
  function linkRow(label,val){return '<button class="ds-row" data-copy="'+esc(val)+'"><span class="ds-t"><span class="ds-lbl">'+esc(label)+'</span><span class="ds-sub ds-mono">'+esc(val)+'</span></span><span class="ds-copy">⧉</span></button>';}
  function actRow(action,label,cls,sub){return '<button class="ds-row'+(cls?" "+cls:"")+'" data-action="'+action+'"><span class="ds-t"><span class="ds-lbl">'+esc(label)+'</span>'+(sub?'<span class="ds-sub">'+esc(sub)+'</span>':'')+'</span></button>';}
  function miniMenu(dl){
    // The instant three-dots menu (no fetch): Download (when available) + Share…,
    // each with a left-aligned drawn icon.
    var h='';
    if(dl){h+='<a class="ds-row" href="/_download/'+encodeURIComponent(curId)+'" download><span class="ds-ic">'+DL_ICON+'</span><span class="ds-t"><span class="ds-lbl">Download</span></span></a>';}
    h+='<button class="ds-row" data-act="open-share"><span class="ds-ic">'+SHARE_ICON+'</span><span class="ds-t"><span class="ds-lbl">Share…</span></span></button>';
    return h;
  }
  function render(info){
    // 'card' mode (reached via the three-dots Share…): drop the Delete row —
    // on the dashboard delete is the card's own trash button. Download lives in
    // the three-dots menu, so it's not repeated here.
    var card=curMode==="card";
    function del(){return card?"":'<div class="ds-sep"></div>'+actRow("delete","Delete link","ds-danger");}
    var c=CHIP[info.state]||CHIP.A;
    var h='<div class="ds-head"><div class="ds-name">'+esc(info.name)+'</div><div class="ds-state '+c[2]+'">'+c[0]+' <span>'+esc(c[1])+'</span></div></div>';
    if(info.state==="A"){
      h+='<div class="ds-sep"></div>'+linkRow("Tailnet link",info.tailnet_url)+'<div class="ds-sep"></div>'
       +actRow("publish_password","Publish with password","ds-primary")
       +actRow("publish_public","Publish publicly","","Anyone with the link can open it")
       +del();
    }else if(info.state==="B"){
      h+='<div class="ds-sep"></div>'+linkRow("External link",info.external_url);
      if(info.password_known&&info.password){h+=linkRow("Password",info.password);}
      else{h+='<div class="ds-row" style="cursor:default"><span class="ds-t"><span class="ds-sub">Password set earlier — rotate to reveal</span></span></div>';}
      h+=actRow("rotate_password","Rotate password")+'<div class="ds-sep"></div>'
       +actRow("make_public","Make public","","Removes the password")
       +actRow("unshare","Stop external sharing")
       +'<div class="ds-sep"></div>'+linkRow("Tailnet link",info.tailnet_url)
       +del();
    }else{
      h+='<div class="ds-sep"></div>'+linkRow("External link",info.external_url)
       +actRow("enable_password","Add password","ds-primary")
       +actRow("unshare","Stop external sharing")
       +'<div class="ds-sep"></div>'+linkRow("Tailnet link",info.tailnet_url)
       +del();
    }
    return h;
  }
  var pop=null,curId=null,curTrigger=null,curMode=null,confirmDel=false;
  function disarmTrash(){var a=document.querySelectorAll('[data-trash].ds-armed');for(var i=0;i<a.length;i++){a[i].classList.remove("ds-armed");a[i].title="Delete";}}
  function close(){if(pop){pop.remove();pop=null;curId=null;curTrigger=null;curMode=null;confirmDel=false;}if(curTrigger)curTrigger.setAttribute("aria-expanded","false");}
  function place(trigger){var r=trigger.getBoundingClientRect();pop.style.top=(r.bottom+6)+"px";var right=window.innerWidth-r.right;pop.style.right=Math.max(8,right)+"px";}
  function openFor(trigger){
    var id=trigger.getAttribute("data-share-trigger");
    close();curTrigger=trigger;curId=id;curMode=trigger.getAttribute("data-menu");confirmDel=false;
    pop=document.createElement("div");pop.className="ds-pop";pop.setAttribute("role","menu");
    pop.innerHTML='<div class="ds-head"><div class="ds-sub">…</div></div>';
    document.body.appendChild(pop);place(trigger);trigger.setAttribute("aria-expanded","true");
    fetch("/_share/"+encodeURIComponent(id)).then(function(r){return r.json();}).then(function(info){if(pop){pop.innerHTML=render(info);place(trigger);}}).catch(function(){toast("Couldn't load");});
  }
  function openOverflow(trigger){
    // The three-dots menu: render instantly, no network. Share… loads the
    // sharing popover on demand (loadShare).
    var id=trigger.getAttribute("data-overflow");
    close();curTrigger=trigger;curId=id;curMode="card";confirmDel=false;
    pop=document.createElement("div");pop.className="ds-pop";pop.setAttribute("role","menu");
    pop.innerHTML=miniMenu(trigger.hasAttribute("data-dl"));
    document.body.appendChild(pop);place(trigger);trigger.setAttribute("aria-expanded","true");
  }
  function loadShare(){
    if(!pop)return;
    pop.innerHTML='<div class="ds-head"><div class="ds-sub">…</div></div>';
    fetch("/_share/"+encodeURIComponent(curId)).then(function(r){return r.json();})
     .then(function(info){if(pop){pop.innerHTML=render(info);if(curTrigger)place(curTrigger);}})
     .catch(function(){toast("Couldn't load");});
  }
  function post(action){
    fetch("/_share/"+encodeURIComponent(curId),{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action:action})})
     .then(function(r){if(r.status===503){toast("External sharing unavailable (no tunnel)");return null;}return r.json();})
     .then(function(info){if(!info)return;if(info.deleted){var onBar=curTrigger&&curTrigger.closest(".ds-float");close();if(onBar){var home=document.querySelector(".ds-home");location.href=home?home.getAttribute("href"):"/";}else{location.reload();}return;}confirmDel=false;if(pop){pop.innerHTML=render(info);if(curTrigger)place(curTrigger);}})
     .catch(function(){toast("Action failed");});
  }
  function trashDelete(pid,btn){
    fetch("/_share/"+encodeURIComponent(pid),{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action:"delete"})})
     .then(function(r){return r.json();}).then(function(info){
       if(info&&info.deleted){var host=btn.closest(".card")||btn.closest("li");if(host){host.remove();}else{location.reload();}toast("Deleted");}
       else{toast("Delete failed");}
     }).catch(function(){toast("Delete failed");});
  }
  document.addEventListener("click",function(e){
    // Card trash: first click arms (turns red), second click deletes with confirm.
    var trash=e.target.closest("[data-trash]");
    if(trash){e.preventDefault();
      if(!trash.classList.contains("ds-armed")){disarmTrash();trash.classList.add("ds-armed");trash.title="Click again to delete";return;}
      var pid=trash.getAttribute("data-trash");trash.classList.remove("ds-armed");trash.title="Delete";trashDelete(pid,trash);return;}
    disarmTrash();
    var ov=e.target.closest("[data-overflow]");
    if(ov){e.preventDefault();if(pop&&curTrigger===ov){close();}else{openOverflow(ov);}return;}
    var trig=e.target.closest("[data-share-trigger]");
    if(trig){e.preventDefault();if(pop&&curTrigger===trig){close();}else{openFor(trig);}return;}
    if(pop&&!e.target.closest(".ds-pop")){close();return;}
    var row=e.target.closest(".ds-row");if(!row||!pop)return;
    if(row.getAttribute("data-act")==="open-share"){loadShare();return;}
    if(row.hasAttribute("data-copy")){confirmDel=false;copy(row.getAttribute("data-copy"));return;}
    var action=row.getAttribute("data-action");if(!action)return;
    if(action==="delete"){if(!confirmDel){confirmDel=true;row.querySelector(".ds-lbl").textContent="Confirm delete?";return;}post("delete");return;}
    confirmDel=false;post(action);
  });
  document.addEventListener("keydown",function(e){if(e.key==="Escape")close();});
  window.addEventListener("resize",function(){if(pop&&curTrigger)place(curTrigger);});
})();
</script>
'''
# Inject the drawn icons into the Share-menu asset (sentinels keep the JS a plain
# literal; the SVGs use single-quoted attrs so they sit safely in the JS strings).
_SHARE_ASSET = (_SHARE_ASSET
                .replace("__LOCK_SVG__", _LOCK_SVG)
                .replace("__KEY_SVG__", _KEY_SVG)
                .replace("__GLOBE_SVG__", _GLOBE_SVG)
                .replace("__DL_ICON__", _DOWNLOAD_SVG)
                .replace("__SHARE_ICON__", _SHARE_SVG))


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
            if not _rate_ok(_client_ip(), "__otp__"):
                return make_response(_otp_form("Too many tries. Wait a minute and try again."), 429)
            if not otp.verify(request.form.get("code", "")):
                resp = make_response(_otp_form("That code didn't work. Try again."), 401)
                resp.headers["Cache-Control"] = "no-store"
                return resp
            resp = make_response("", 303)
            resp.headers["Location"] = request.path
            resp.set_cookie("drop_otp", otp.cookie_token(otp.read_secret()),
                            max_age=7 * 24 * 3600, httponly=True, samesite="Lax")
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
        resp.set_cookie("drop_index_auth", index_hash, max_age=15 * 60,
                        httponly=True, samesite="Lax")
        return resp

    if index_hash and request.cookies.get("drop_index_auth") != index_hash:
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
    if _gallery_enabled():
        body = _render_gallery(pages, request.args.get("view", "preview"), sort)
    else:
        body = _INDEX_TEMPLATE.format(
            controls=_sort_control(sort, None),
            listing=_list_items(pages) if pages else "<p>No pages published.</p>")
    body = body + _SHARE_ASSET
    # The OTP enroll control is a management surface → tailnet + management only
    # (its /_index-otp calls 404 over the tunnel, so never render it there).
    if not _request_is_external() and _management_allowed():
        body = body + _otp_control()
    resp = make_response(body, 200)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _otp_control() -> str:
    """A floating 'External access (OTP)' control for the tailnet dashboard:
    toggle enrollment, reveal the QR + otpauth:// string + secret for 1Password
    / Google Authenticator."""
    on = "1" if otp.is_enabled() else ""
    return _OTP_CONTROL.replace("__ON__", on)


_OTP_CONTROL = """\
<style>
 .ds-otpc{position:fixed;left:12px;bottom:12px;z-index:50;font-family:system-ui}
 .ds-otpc .tgl{font:inherit;font-size:12.5px;cursor:pointer;display:inline-flex;gap:7px;align-items:center;
   padding:7px 12px;border-radius:999px;background:Canvas;color:CanvasText;
   border:0.5px solid color-mix(in srgb, CanvasText 22%, transparent);box-shadow:0 1px 5px rgba(0,0,0,.08)}
 .ds-otpc .dot{width:8px;height:8px;border-radius:50%;background:color-mix(in srgb, CanvasText 30%, transparent)}
 .ds-otpc.on .dot{background:#1ca45c}
 .ds-otpc .pop{position:absolute;left:0;bottom:44px;width:300px;max-width:80vw;padding:16px;border-radius:12px;
   background:Canvas;color:CanvasText;border:0.5px solid color-mix(in srgb, CanvasText 18%, transparent);
   box-shadow:0 12px 34px rgba(0,0,0,.22);text-align:center}
 .ds-otpc .pop[hidden]{display:none}
 .ds-otpc .pop .qr{color:CanvasText;line-height:0;margin:2px auto 12px;max-width:180px}
 .ds-otpc .pop .qr svg{width:100%;height:auto}
 .ds-otpc .pop .lbl{font-size:11px;letter-spacing:.05em;text-transform:uppercase;
   color:color-mix(in srgb, CanvasText 45%, transparent);margin:10px 0 2px;text-align:left}
 .ds-otpc .pop code{display:block;font:12px ui-monospace,Menlo,monospace;word-break:break-all;text-align:left;
   background:color-mix(in srgb, CanvasText 6%, transparent);padding:7px 9px;border-radius:7px}
 .ds-otpc .pop .off{margin-top:14px;font:inherit;font-size:12.5px;cursor:pointer;color:#d6362c;
   background:none;border:0;padding:4px}
 .ds-otpc .hint{font-size:12px;color:color-mix(in srgb, CanvasText 55%, transparent);margin:0 0 6px}
</style>
<div class="ds-otpc" id="ds-otpc" data-on="__ON__">
 <button class="tgl" id="ds-otp-tgl"><span class="dot"></span> External access (OTP)</button>
 <div class="pop" id="ds-otp-pop" hidden></div>
</div>
<script>
(function(){
 var root=document.getElementById("ds-otpc"),
     tgl=document.getElementById("ds-otp-tgl"),
     pop=document.getElementById("ds-otp-pop");
 function enabled(){return root.getAttribute("data-on")==="1";}
 function paint(){root.classList.toggle("on",enabled());}
 function post(action){
  return fetch("/_index-otp",{method:"POST",headers:{"Content-Type":"application/json"},
    body:JSON.stringify({action:action})}).then(function(r){return r.json();});
 }
 function showOn(info){
  root.setAttribute("data-on","1");paint();
  pop.innerHTML='<p class="hint">Scan in 1Password / Google Authenticator, or paste the string.</p>'+
   '<div class="qr">'+info.qr_svg+'</div>'+
   '<div class="lbl">otpauth</div><code>'+info.uri+'</code>'+
   '<div class="lbl">secret</div><code>'+info.secret+'</code>'+
   '<button class="off" id="ds-otp-off">Disable external access</button>';
  pop.hidden=false;
  document.getElementById("ds-otp-off").onclick=function(){
   post("off").then(function(){root.setAttribute("data-on","");paint();pop.hidden=true;});
  };
 }
 tgl.onclick=function(){
  if(!pop.hidden){pop.hidden=true;return;}
  post("on").then(showOn);
 };
 document.addEventListener("click",function(e){
  if(!root.contains(e.target))pop.hidden=true;
 });
 paint();
})();
</script>
"""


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
    return request.cookies.get("drop_index_auth") == h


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
    if _request_is_external() or not _management_allowed():
        abort(404)
    action = (request.get_json(silent=True) or {}).get("action", "")
    if action == "off":
        otp.disable()
        return make_response({"enabled": False}, 200)
    if action == "on":
        import socket
        secret = otp.enable()
        uri = otp.provisioning_uri(secret, f"drop ({socket.gethostname()})")
        return make_response({"enabled": True, "secret": secret, "uri": uri,
                              "qr_svg": otp.qr_svg(uri)}, 200)
    return make_response({"error": "bad_action"}, 400)


@app.route("/_share/<page_id>", methods=["GET", "POST"])
def share_endpoint(page_id: str):
    if _request_is_external() or not _management_allowed():
        abort(404)
    page = storage.get_page(page_id)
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


# ---- Page serving ----

# Styled to drop's own interface language: system Canvas/CanvasText colors
# (auto light/dark), the .ds-primary blue accent (#0a74e6 / #4a9bff), the 🔑
# password glyph, hairline borders and small radii — same vocabulary as the
# dashboard and the Share menu. The {err} block uses a __ERR__ sentinel so the
# CSS braces need no escaping; it's filled by _login_form().
_LOGIN_FORM = """\
<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>drop — password</title>
<style>
 html{color-scheme:light dark}
 *{box-sizing:border-box}
 body{margin:0;min-height:100vh;background:Canvas;color:CanvasText;
   font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,sans-serif;
   display:grid;place-items:center;padding:24px}
 .card{width:100%;max-width:20rem;padding:28px 26px 22px;text-align:center;
   border:0.5px solid color-mix(in srgb, CanvasText 16%, transparent);
   border-radius:14px;background:Canvas;box-shadow:0 10px 34px rgba(0,0,0,.14)}
 @media (prefers-color-scheme:dark){.card{box-shadow:0 10px 34px rgba(0,0,0,.4)}}
 .key{line-height:0;margin:2px 0 14px;color:color-mix(in srgb, CanvasText 55%, transparent)}
 .key svg{width:34px;height:34px}
 h1{margin:0 0 4px;font-size:1.25rem;font-weight:600;letter-spacing:-.01em}
 .sub{margin:0 0 20px;font-size:13.5px;line-height:1.45;
   color:color-mix(in srgb, CanvasText 55%, transparent)}
 form{display:grid;gap:9px}
 input[type=password]{width:100%;font:inherit;font-size:1rem;text-align:center;
   padding:12px 14px;color:CanvasText;background:color-mix(in srgb, CanvasText 5%, transparent);
   border:0.5px solid color-mix(in srgb, CanvasText 20%, transparent);border-radius:10px;
   outline:none;transition:border-color .15s, box-shadow .15s}
 input[type=password]::placeholder{color:color-mix(in srgb, CanvasText 45%, transparent)}
 input[type=password]:focus{border-color:#0a74e6;box-shadow:0 0 0 3px color-mix(in srgb,#0a74e6 22%,transparent)}
 @media (prefers-color-scheme:dark){
   input[type=password]:focus{border-color:#4a9bff;box-shadow:0 0 0 3px color-mix(in srgb,#4a9bff 26%,transparent)}}
 button{font:inherit;font-weight:600;font-size:.95rem;color:#fff;background:#0a74e6;
   border:0;border-radius:10px;padding:12px 16px;cursor:pointer;transition:filter .15s,transform .02s}
 @media (prefers-color-scheme:dark){button{background:#4a9bff;color:#06121f}}
 button:hover{filter:brightness(1.06)}
 button:active{transform:translateY(1px)}
 button:focus-visible{outline:2px solid #0a74e6;outline-offset:2px}
 .err{margin:0 0 14px;font-size:12.5px;text-align:left;color:#d6362c;
   background:color-mix(in srgb,#d6362c 9%,transparent);
   border:0.5px solid color-mix(in srgb,#d6362c 32%,transparent);border-radius:9px;padding:8px 11px}
 @media (prefers-color-scheme:dark){.err{color:#ff5248;
   background:color-mix(in srgb,#ff5248 12%,transparent);
   border-color:color-mix(in srgb,#ff5248 34%,transparent)}}
 .foot{margin-top:18px;font-size:12px;color:color-mix(in srgb, CanvasText 45%, transparent)}
 .foot b{color:color-mix(in srgb, CanvasText 72%, transparent);font-weight:600}
 .sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap;border:0}
</style>
</head><body>
 <main class="card">
  <div class="key" aria-hidden="true">__KEY_SVG__</div>
  <h1>Password required</h1>
  <p class="sub">This drop is password-protected.</p>
__ERR__
  <form method="post">
   <label class="sr-only" for="pw">Password</label>
   <input id="pw" type="password" name="password" placeholder="Password" autocomplete="current-password" autofocus>
__OTP_FIELD__
   <button type="submit">View</button>
  </form>
  <p class="foot">Shared with <b>drop</b></p>
 </main>
</body></html>
"""


# The dashboard's external gate: a 6-digit authenticator code (master TOTP).
# Reuses _LOGIN_FORM's stylesheet; the field is numeric (name="code").
_OTP_FORM = _LOGIN_FORM.replace(
    "input[type=password]", "input[type=text]"
).replace(
    "<title>drop — password</title>", "<title>drop — code</title>"
).replace(
    "<h1>Password required</h1>", "<h1>Enter your code</h1>"
).replace(
    '<p class="sub">This drop is password-protected.</p>',
    '<p class="sub">Open your authenticator and enter the 6-digit code.</p>'
).replace(
    '''   <label class="sr-only" for="pw">Password</label>
   <input id="pw" type="password" name="password" placeholder="Password" autocomplete="current-password" autofocus>
__OTP_FIELD__
   <button type="submit">View</button>''',
    '''   <label class="sr-only" for="code">Authenticator code</label>
   <input id="code" type="text" name="code" placeholder="000000" inputmode="numeric"
          autocomplete="one-time-code" pattern="[0-9 ]*" maxlength="9" autofocus>
   <button type="submit">Continue</button>'''
)


def _otp_form(error_msg: str = "") -> str:
    err = (f'<p class="err" role="alert">{html.escape(error_msg)}</p>'
           if error_msg else "")
    return _OTP_FORM.replace("__ERR__", err).replace("__KEY_SVG__", _KEY_SVG)


# The extra "or a code" field injected into the page login form when the master
# TOTP is enrolled (owner-bypass). type=text so the password-input styling in
# _LOGIN_FORM's CSS does not apply — a thin inline style keeps it on-brand.
_OTP_FIELD_HTML = (
    '   <div style="margin:4px 0 2px;font-size:11.5px;letter-spacing:.04em;'
    'text-transform:uppercase;color:color-mix(in srgb, CanvasText 42%, transparent)">or a code</div>\n'
    '   <label class="sr-only" for="code">Authenticator code</label>\n'
    '   <input id="code" type="text" name="code" placeholder="000000" inputmode="numeric"\n'
    '          autocomplete="one-time-code" pattern="[0-9 ]*" maxlength="9"\n'
    '          style="width:100%;font:inherit;font-size:1rem;text-align:center;padding:12px 14px;'
    'color:CanvasText;background:color-mix(in srgb, CanvasText 5%, transparent);'
    'border:0.5px solid color-mix(in srgb, CanvasText 20%, transparent);border-radius:10px;outline:none">'
)


def _login_form(error_msg: str = "", *, with_otp: bool = False) -> str:
    err = (f'<p class="err" role="alert">{html.escape(error_msg)}</p>'
           if error_msg else "")
    otp_field = _OTP_FIELD_HTML if with_otp else ""
    return (_LOGIN_FORM.replace("__ERR__", err)
            .replace("__KEY_SVG__", _KEY_SVG)
            .replace("__OTP_FIELD__", otp_field))


@app.route("/p/<page_id>/", defaults={"filepath": ""})
@app.route("/p/<page_id>/<path:filepath>")
def serve_page(page_id: str, filepath: str):
    page = storage.get_page(page_id)
    if page is None or page.type != "static":
        abort(404)

    # Tailnet-only invariant: a no-password, non-public page is confined to the
    # tailnet. A request arriving over the public tunnel gets a plain 404 — we
    # don't even reveal the page exists.
    if _request_is_external() and _is_tailnet_only(page):
        abort(404)

    # Slug in URL: /p/<id>/<name>/file → strip the leading <name>/
    if page.name and filepath.startswith(page.name + "/"):
        filepath = filepath[len(page.name) + 1:]
    elif page.name and filepath == page.name:
        filepath = ""

    # Auth check — the page password guards the PUBLIC tunnel only. On the
    # trusted tailnet (no CF-* headers) the page opens without it: tailnet
    # membership is already the owner's authorization, and a tailnet-only page
    # has no password at all, so a shared-out page shouldn't suddenly gate the
    # owner's own tailnet. The password exists to protect the page once its
    # link reaches the public internet.
    cookie_name = f"drop_auth_{page_id}"
    if page.password_hash and _request_is_external():
        # Either the page's own password cookie, or the master-TOTP owner cookie
        # (a valid code = "I'm the owner", opens any shared page).
        if (request.cookies.get(cookie_name) != page.password_hash
                and not otp.cookie_ok(request.cookies.get("drop_otp"))):
            # 401, not 200: an unauthenticated GET must not look "healthy" to
            # uptime monitors / CDNs, and the password form must never be
            # cached in place of the real content. No WWW-Authenticate header
            # (the gate is cookie-based, not HTTP Basic).
            resp = make_response(_login_form(with_otp=otp.is_enabled()), 401)
            resp.headers["Cache-Control"] = "no-store"
            return resp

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
        if getattr(page, "back_bar", True) and not _request_is_external():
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
            and not _request_is_external()):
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


def _zip_folder(page) -> bytes:
    """In-memory zip of a folder page's published files (manifest rules)."""
    m = load_manifest(page.source)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in iter_published(page.source):
            target = safe_path(page.source, rel, manifest=m)
            if target is not None and target.is_file():
                zf.write(target, arcname=rel)
    return buf.getvalue()


@app.route("/_download/<page_id>")
def download_page(page_id: str):
    """Download a page's bytes: a single file as an attachment, a folder as a
    .zip. Same access gate as serve_page; apps have no download (404)."""
    page = storage.get_page(page_id)
    if page is None or page.type != "static":
        abort(404)
    if _request_is_external() and _is_tailnet_only(page):
        abort(404)
    # Password guards the public tunnel only; served freely on the tailnet
    # (same stance as serve_page).
    if page.password_hash and _request_is_external():
        if (request.cookies.get(f"drop_auth_{page_id}") != page.password_hash
                and not otp.cookie_ok(request.cookies.get("drop_otp"))):
            resp = make_response(_login_form(with_otp=otp.is_enabled()), 401)
            resp.headers["Cache-Control"] = "no-store"
            return resp
    src = page.source
    if src.is_dir():
        # send_file handles RFC 5987 encoding + quoting of a non-ascii / quote-bearing
        # name (a hand-built Content-Disposition would 500 under werkzeug's latin-1
        # header encoding, e.g. a Cyrillic folder name).
        return send_file(io.BytesIO(_zip_folder(page)), mimetype="application/zip",
                         as_attachment=True, download_name=f"{page.name or page_id}.zip")
    if not src.is_file():
        abort(404)
    return send_file(str(src), as_attachment=True, download_name=src.name)


@app.route("/p/<page_id>/", methods=["POST"], defaults={"filepath": ""})
@app.route("/p/<page_id>/<path:filepath>", methods=["POST"])
def auth_page(page_id: str, filepath: str):
    page = storage.get_page(page_id)
    if page is None or page.type != "static":
        abort(404)

    # Same tailnet-only gate as the GET path (a tailnet-only page has no
    # password form, but never accept a login attempt for it over the tunnel).
    if _request_is_external() and _is_tailnet_only(page):
        abort(404)

    if not _rate_ok(_client_ip(), page_id):
        return make_response(_login_form("Too many tries. Wait a minute and try again.",
                                         with_otp=otp.is_enabled()), 429)

    password = request.form.get("password", "")
    if verify_password(password, page.password_hash):
        # Success — set the page cookie and redirect to GET.
        resp = make_response("", 303)
        resp.headers["Location"] = request.path
        resp.set_cookie(f"drop_auth_{page_id}", page.password_hash,
                        max_age=15 * 60, httponly=True, samesite="Lax")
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
        if not _rate_ok(_client_ip(), "__otp__"):
            return make_response(_login_form("Too many tries. Wait a minute and try again.",
                                             with_otp=True), 429)
        if otp.verify(code):
            resp = make_response("", 303)
            resp.headers["Location"] = request.path
            resp.set_cookie("drop_otp", otp.cookie_token(otp.read_secret()),
                            max_age=7 * 24 * 3600, httponly=True, samesite="Lax")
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
