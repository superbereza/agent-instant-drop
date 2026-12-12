---
name: drop
description: Drop files, apps, or prototypes to your human via drop CLI
---

# Agent Instant Drop

Drop any file, app, or prototype to your human.

**Static pages are tailnet-only by default** (no password, served only over your
tailnet; a request arriving over the public Cloudflare tunnel gets a 404). To
share one **externally**, pass `--external` — it exposes the page over the
tunnel and protects it with an auto-password. `--public` = served externally
with **no** password (explicit opt-out). The server enforces this: **no password
⇒ not reachable from the internet.** (Apps are unchanged: basic auth by default.)

**The page password guards the public tunnel only.** Over your **tailnet** an
`--external` page opens **without** the password — tailnet membership is already
your authorization, and a tailnet-only page has no password either, so sharing a
page out never makes it suddenly prompt on your own devices. The password form
only ever appears over the tunnel. (On a **shared** tailnet this means a page
password doesn't hide the page from other tailnet peers — use an index password
or tailnet ACLs for that.)

> **Invoking `drop`:** call `drop` directly. It builds its own venv on first run, so there's no separate setup step.

## Quick Start

```bash
# Start the static server (once)
drop start

# Publish a static page — tailnet-only, no password (default)
drop add ./report.html --desc "Weekly report"
# → https://<host>.ts.net:9443/p/abc.../
# →   (tailnet-only — no password; blocked on the public tunnel)

# Share it externally — tunnel link + auto-password
drop add ./report.html --external
# → https://<random>.trycloudflare.com/p/abc.../
# → Password: xK9mP2qLx

# Explicit public page (external, NO password)
drop add ./public.html --public

# Custom password (also makes it reachable externally, behind that password)
drop add ./secret.html --password mysecret

# Register an app — basic auth is added automatically
drop add ./app --run "flask run --host 127.0.0.1 --port 5000" --port 5000 --name api
# → App registered
# → Auth: basic (drop / 8wK2mP4qLxNR)

# Public app (no auth)
drop add ./demo --run "python -m http.server 7777 --bind 127.0.0.1" --port 7777 --public

# Custom basic auth credentials
drop add ./app --run "..." --port 5000 --auth basic:admin:s3cret

# Run the app (spawns app + proxy + cloudflared tunnel atomically)
drop start api
# → App started: https://abc.trycloudflare.com/
# →   Auth: basic (drop / <see add output>)

# Tail its logs
drop logs api          # app log
drop logs api --proxy  # proxy log
drop logs api --tunnel # cloudflared log
drop logs api -f       # follow mode

# Stop
drop stop api
```

## Commands

| Command | What |
|---------|------|
| `drop start [--port N]` | Start static server (default: 8080) |
| `drop start <name>` | Start a registered app |
| `drop start <name> --auth-insecure` | Allow cleartext basic auth (skip tunnel requirement) |
| `drop stop` / `drop stop <name>` | Stop server / app |
| `drop status` | Health/URL overview: server state, the **resolved public URL** to share (+ its source), tailnet URL, cloudflare tunnel + **liveness probe**, page count |
| `drop add <path>` | Publish static page tailnet-only (no password; 404 over the tunnel) |
| `drop add <path> --external` | Expose over the tunnel + auto-password; prints the tunnel link |
| `drop add <path> --public` | Served externally with **no** password (explicit) |
| `drop add <path> --run "cmd" --port N` | Register an app |
| `drop list` / `drop list -a` | List pages from cwd / all pages |
| `drop logs <name> [--proxy|--tunnel] [-f]` | Tail a per-page log |
| `drop remove <id|name>` | Remove a registered page |
| `drop cleanup` | Remove entries whose source file no longer exists |
| `drop index-password [PASS]` | Gate the dashboard with a password **even on the tailnet** (`--clear` → free tailnet enumeration). The dashboard is always 404 over the tunnel regardless. |
| `drop index-path [SEG]` | Move the dashboard to a secret path `/<SEG>/` (`/`→404); `--random` generates one, `--clear` moves it back to `/`, no args prints the current path. |
| `drop gallery [on\|off\|status\|warm]` | Toggle the dashboard **preview gallery** — a grid of thumbnail previews of every shared link with a list/preview toggle. Off by default. `warm` (re)builds the thumbnail cache (`--force` rebuilds all). |
| `drop-install-browser` | Install a headless chromium (Playwright's `chromium-headless-shell`) so HTML pages/decks/folders/apps get static thumbnails too. Image & PDF thumbnails need no browser. |
| `drop index-otp [--on\|--off]` | Enrol/disable a **master TOTP**. `--on` prints a QR + `otpauth://` string (1Password / Google Authenticator) and opens the dashboard over the tunnel behind a 6-digit code; a valid code also opens **any** shared page (owner-bypass). `--off` disables; no flag prints state. Also toggled from the tailnet dashboard's **External access (OTP)** control. |
| `drop unfurl [--reset]` | Show the **UA tally** of external hits on `--public` pages (count · recognised crawler? · last seen · User-Agent) — use it to spot link-preview bots drop doesn't know yet. `--reset` clears it. See **Link-preview cards** below. |
| `drop tunnel claim [--name L] [--zone Z]` | **Claim a magic stable domain** for this machine (`<adjective>-drop.<zone>` + named tunnel + service + pin) in one go; `drop tunnel release` tears it all down (incl. DNS). See **Stable external domain** below. |
| `drop tunnel url [URL] [--clear]` | Pin a managed external base **by hand** (when a tunnel is managed some other way); no args shows it, `--clear` reverts to quick tunnels. |

## Dashboard gate, gallery & the back bar

**The dashboard** (the `/` listing / gallery of all your links) is a **tailnet-only
surface**: a request arriving over the public Cloudflare tunnel always gets a plain
404, so the list can never leak to the internet. On the tailnet it **enumerates
freely with no password** by default. Set a password with **`drop index-password`**
only when you want it gated even on the tailnet (e.g. you've let someone else into
your tailnet); `--clear` returns to free tailnet enumeration.

- **`drop index-path <seg>`** moves the dashboard to a secret path `/<seg>/` and makes
  `/` return 404 — a pure-obscurity layer on top of the tailnet gate (a path leaks into
  logs/history, so it is *not* a substitute for the password). `--random` generates a
  segment, `--clear` moves it back to `/`. The `← drop` back bar follows the path.
- **`drop gallery on`** turns the dashboard into a **preview grid**: each shared link is
  a **static thumbnail** (lazy `<img>`) with a **list ⇄ preview** toggle (`?view=`). `off`
  reverts to the plain list; `status` prints the current state. Thumbnails are cached
  under `~/.drop/thumbs/` and rebuilt on demand (stale when the source is newer).
  - **Images & PDFs** render with **no browser** (PyMuPDF) — always thumbnailed.
  - **HTML / decks / folders / apps** are screenshotted by a headless chromium, which is
    **optional**: install it once with **`drop-install-browser`**; until then those cards
    fall back to the old live iframe. A page with no available thumbnail also falls back
    to the live iframe.
  - **`drop gallery warm`** (re)builds the cache for every page now (`--force` rebuilds
    even fresh ones); image/PDF thumbnails are also warmed automatically when a page is
    added. `/_thumb/<id>` serves a cached PNG (gated exactly like the dashboard).
- **Date sort** — the dashboard (list and gallery) sorts by date added, newest first by
  default. A **Newest ⇄ Oldest** toggle sits top-right in the header beside the
  view toggle; it's a per-request URL param (`?sort=desc|asc`), no stored setting.
- **`drop index-otp --on`** enrols a **master TOTP** (one per instance, secret in
  `~/.drop/index_otp`, 0600) and **exposes the dashboard over the tunnel** behind a
  6-digit authenticator code — the one case `/` is reachable externally. The same code
  is an **owner-bypass**: entering it opens **any** `--external`/`--public` page without
  that page's password (the page login form grows an "or a code" field only while the
  secret is enrolled). A correct code sets a **7-day** cookie. Enrol from the terminal
  (QR + `otpauth://` for 1Password / Google Authenticator; the CLI `--on` enables
  immediately) or from the tailnet dashboard's **External access (OTP)** control —
  which requires **confirming a code** before it turns on (scan → enter a code →
  on, guarding against a mis-scanned secret) and then shows the **external connect
  link** (the public tunnel dashboard URL) to open/share. `--off` reverts to the dashboard being
  tailnet-only (404 over the tunnel). **Management (/_share) and Download stay
  tailnet-only** even with OTP on — the external dashboard is read/preview; tailnet-only
  pages stay 404 externally regardless.
- **Markdown rendering** — a published `.md` / `.markdown` page is served as a **rendered,
  themed HTML page** (light/dark, like everything else) — no need to rewrite it as HTML.
  Headings, fenced code, tables, blockquotes, images all render; the `← drop` bar is injected
  as usual. A ` ```mermaid ` fenced block renders as a **diagram** (flowcharts, sequence,
  class, state, ER, gantt, … — mermaid.js loads from a CDN only on pages that have one, so the
  viewer needs internet). The **Download** icon still gives the **raw** `.md` file. (Single-file
  `.md` pages resolve only absolute image URLs; publish a folder for local images.)
- **PDF viewing** — a published `.pdf` page opens in the **browser's native PDF viewer**:
  it's streamed directly (via HTTP Range requests, so the first page shows fast and large
  PDFs don't block), and the native viewer carries its own download/print controls. Grab the
  file from the dashboard/gallery **Download** (↓) icon, the Share menu, or `/_download/<id>`.
  (A PDF is served inline, not wrapped in an HTML page — an embedded PDF loads slowly on many
  browsers, especially mobile.)
- **Dark theme** — the dashboard, gallery, and the injected `← drop` bar / Share popover
  **follow the browser (OS) light/dark theme** (CSS system colors). The injected bar
  additionally **adapts to the host page's own background**, picking a contrasting
  (black/white) ink; it falls back to the browser theme when the page has no solid
  background. Nothing to configure.
- **Floating pills** — every served page gets two floating oval pills: a `← drop`
  pill (back to the dashboard) top-left, and a bubble with Download (↓) + Share
  top-right. This is **per-page and ON by default**; turn it off for a page with
  `drop add … --no-back-bar` or `drop update <id> --no-back-bar` (and back on with
  `--back-bar`). HTML pages get the pills injected directly; **PDFs, images and
  other files are wrapped in a thin HTML view shell** (the file loads inside via
  `?raw=1`, Range-preserved, native PDF viewer) so the pills appear on every page
  type — `/_download/<id>` and the ↓ pill still serve the real file.
  **Never injected over the public tunnel** — a page you share out stays clean (the
  dashboard is 404 externally, so the bar would be a dead link that hints the private
  dashboard exists).
- **Share control** — the bar (and every gallery card / list row) carries a **Share**
  menu to manage a page without the CLI: copy the tailnet link; publish externally
  **with a password** or **publicly** (no password → open to anyone with the link);
  once published, **see and copy the password** and the external link; rotate the
  password; switch between password/public; **close sharing** (back to tailnet-only);
  and **delete** the link (two-tap confirm). It drives the tailnet-only `/_share/<id>`
  endpoint, so it is **never reachable over the tunnel**, and when an index password is
  set it is gated by that password too. Publishing starts the cloudflared tunnel as
  needed. (Passwords are stored in cleartext under `~/.drop/pages.json` so the menu can
  show them — a tailnet-local file; they are never sent over the tunnel.)
- **Download** — the bar (and every gallery card / list row, for file/folder pages) carries
  a **Download** icon (↓, left of Share ↑). It links the tailnet-only **`/_download/<id>`**
  endpoint: a single-file page downloads as that file; a folder page downloads as a `.zip`
  of its published files; apps have no download. Same access gate as the page itself
  (tailnet-only pages 404 over the tunnel; a password page needs its cookie).

## Link-preview cards (unfurl)

A **`--public`** page (no password) pasted into Telegram, Slack, Discord, WhatsApp,
X/Twitter, LinkedIn, iMessage, … **unfurls into a card**: title = the page's name (or
id), description = `--desc` (else "Shared with drop"), image = its gallery thumbnail.
drop recognises known preview crawlers by User-Agent and, **over the public tunnel
only, at the page root only**, hands them a tiny `og:*` / `twitter:*` document; every
human still gets the real bytes, untouched. The image is served at the public
`/_og/<id>.png` (public pages only — password / tailnet-only pages 404 there and never
get a card). A page with no thumbnail (e.g. HTML on a host with no browser) still gets
a title + description card. Every external request to a public page is tallied by
User-Agent in `~/.drop/unfurl_ua.json` — `drop unfurl` shows it (bots drop doesn't
recognise show `CRAWLER no`; add their token to `unfurl.CRAWLER_TOKENS`). Password
pages and apps don't unfurl.

> **Before you hand a link to your human:** the URL `drop add` prints is the *resolved
> public base*. If it's a `127.0.0.1` loopback (drop couldn't determine a shareable
> address), run **`drop status`** to get the real tailnet/tunnel URL and to confirm the
> cloudflare tunnel is alive (a quick-tunnel can be a zombie: process up, URL dead). For
> a stable deployment, set the authoritative URL once via **`DROP_PUBLIC_URL`** or
> `~/.drop/base_url` (e.g. your `tailscale serve` HTTPS URL) — `drop add` then prints that.

## Flags for `drop add`

- `--name <slug>` / `-n <slug>` — short slug used in URLs and as a stable handle
- `--desc <text>` / `-d <text>` — description for `drop list`
- `--password [PASS]` / `-p [PASS]` — static-page password (also makes the page reachable externally, behind it). Default when omitted: no password for a plain `add`, auto-generated for `--external`.
- `--external` — static only: expose the page over the public tunnel and print the tunnel link; auto-passwords it unless `-p`/`--public` says otherwise. Without this flag a static page is tailnet-only.
- `--public` — serve with no auth AND expose externally (public, no password). Apps and pages.
- `--no-back-bar` — static only: don't inject the `← drop` nav bar into this page's HTML (default: injected).
- `--allow-tmp` — publish even from a temporary directory (`/tmp`, `/var/tmp`, the OS temp dir, …). **Default: refused.** drop serves from the source path (it does not copy the content), so a page published from `/tmp` 404s on the next reboot / tmp-cleanup. Copy the file somewhere durable (e.g. under `~/`) and publish that instead; pass `--allow-tmp` only for a genuinely throwaway drop you don't need to survive a reboot.
- `--run <cmd>` / `-r <cmd>` — command to spawn (makes the entry an app)
- `--port <N>` — app port (required with `--run`)
- `--auth basic[:user:pass]` — explicit basic auth for apps (default: auto-gen `drop:<12char>`)
- `--rewrite-host` — proxy rewrites `http://localhost:<port>` in text bodies (for SPAs that hardcode it)
- `--allow-side-door` — apps only: start even if the app binds a public interface (auth then protects the tunnel only, not the direct app port)
- `--base-url <url>` — override the printed base URL (e.g. your tunnel/tailnet URL) when auto-detection can't reach it

## Flags for `drop start`

- `--port <N>` — server port (only when starting the static server, default 8080)
- `--host <ip>` — override detected IP for URL output
- `--no-tunnel` — skip cloudflared
- `--auth-insecure` — allow cleartext basic auth without tunnel (override)

## Auth model

**Static pages** use a cookie-form login. Submit password → cookie set (15 min, httponly) → content served. Auto-generated passwords are 10 chars. Rate limit: 5 attempts/min per source IP, plus a global cap of 30/min per page (the source IP is the real TCP peer, never a client-supplied `X-Forwarded-For`).

**Tailnet-only gate.** A page with no password and no `--public` is served only over the tailnet. The server tells the paths apart by the `CF-Connecting-IP`/`CF-Ray` headers that cloudflared stamps on every tunnel request (the client can't strip them), so a tunnel request to such a page gets a plain 404 — it can't leak to the internet. Give it a password (or `--external`/`--public`) to make it reachable from outside. This assumes cloudflared is the only public ingress; a different external proxy that doesn't set `CF-*` would need the check extended (`_request_is_external` in `server.py`).

**Dashboard (`/`)** is tailnet-only: over the public tunnel it is always 404. On the tailnet it enumerates your pages **freely with no password** by default. Set a password with `drop index-password` to require it even on the tailnet (cookie-form login); `drop index-path` can additionally move the listing to a secret path with `/`→404.

**Apps** sit behind a thin reverse proxy that does HTTP basic auth. Proxy:
- Validates path starts with `/` (SSRF guard)
- Rejects `Upgrade` (WebSocket) requests with 501 (V1 limitation)
- Passes through HTTP/1.1 GET/POST/etc and 30x redirects
- With `--rewrite-host`: replaces `http://localhost:<app_port>` in text response bodies with the tunnel origin (for SPAs)

### Important: side door

The proxy guards itself. Your app's own port still listens wherever you bound it. If you bind `0.0.0.0` on a public IP, **the app port is reachable bypassing the proxy** — drop refuses to start in this case (probe after spawn). Override with `--allow-side-door` in your `Page` registration (advanced; CLI flag pending).

**Best practice:** always bind apps to `127.0.0.1` when using `--auth`:

```bash
drop add ./api --run "flask run --host 127.0.0.1 --port 5000" --port 5000
```

### `--auth` requires a tunnel

basic-auth credentials transmitted over plain HTTP travel in base64 (cleartext). v2 refuses to start an auth app without a tunnel unless you pass `--auth-insecure`.

## Tunnel (NAT + HTTPS)

drop uses cloudflared quick-tunnels to give your app an HTTPS URL.

> **One-time setup:** tunnels need `cloudflared` (and, on Linux, a background systemd
> service). Run **`drop-install-env`** once to install them into `~/.drop/` (a stable
> location that survives plugin updates). `drop` will also tell you when a tunnel command
> needs it. Tear it all down — service, cloudflared, venvs — with **`drop-uninstall-env`**.

- Behind NAT: tunnel auto-starts.
- Apps with `--auth`: tunnel always attempted (HTTPS termination for basic auth).
- cloudflared logs land in `~/.drop/logs/<page_id>.tunnel.log` — no PIPE-buffer hangs (v1 bug fixed).
- No automatic restart: if cloudflared crashes after `drop start`, `drop stop <app> && drop start <app>` to recover (V3 backlog: named tunnels + watchdog process).

### Stable external domain — `drop tunnel claim`

Quick-tunnels get a **new random `*.trycloudflare.com` URL on every restart**. For a
**permanent, memorable** external address, let the machine claim its own magic
subdomain in one command:

```bash
drop tunnel claim                       # → https://fabulous-drop.powrd.cc (random magic name)
drop tunnel claim --name team-drop      # force a specific label
drop tunnel claim --zone example.com --port 8090   # custom zone / origin port
drop tunnel release                     # tear it ALL down (service + DNS + tunnel + pin)
```

`claim` picks a `<adjective>-drop` label, creates a **named** Cloudflare tunnel,
routes `<label>.<zone>` DNS to it, installs an always-on service (**systemd --user**
on Linux, **launchd** on macOS), and pins it as the external base — so every external
share becomes `https://<label>.<zone>/p/<id>/`, stable forever, and drop stops
spawning quick tunnels. It's idempotent (re-running self-heals the same name) and
rolls back cleanly on failure. `release` reverses everything, including deleting the
DNS CNAME (via the zone cert's API token) — nothing dangling left behind.

**Prerequisite:** the machine needs the zone cert at `~/.cloudflared/cert.pem` — a
one-time `cloudflared tunnel login` in a browser (or a copied cert). `claim` detects
its absence and tells you; it never opens a browser itself.

Exposure is unchanged: only pages you explicitly share (`--external` / `--public`)
are reachable on the domain; the dashboard and tailnet-only pages still 404 over it
(the `CF-*` gate works the same for a named tunnel).

**Manual pin** (when a tunnel is managed some other way) — `drop tunnel url`:

```bash
drop tunnel url https://my.domain       # pin an external base by hand
drop tunnel url                         # show the pinned base (or "none")
drop tunnel url --clear                 # revert to quick tunnels
drop tunnel ensure                      # when managed: probe the domain only (no spawn)
```

## Publishing Directories (Manifest Required)

```bash
cat > ./project/.drop-publish << 'EOF'
index.html
assets/**
EOF

drop add ./project/
```

Manifest patterns: exact files (`index.html`), single-segment globs (`*.html` matches top-level `.html` **only** — it does not cross `/`, so it won't publish `private/x.html`), directory prefixes (`assets` / `assets/`), and recursive globs (`assets/**`, or bare `**` for everything).

`.env`, `.env.*`, and `.envrc` files are always blocked, even if in the manifest (except `.env.example`).

## Tips

- **`cd` to project first, then `drop add .`** — paths are stored absolute; `drop list` filters by cwd.
- **Always bind apps to `127.0.0.1` with `--auth`** — side door is real.
- **Save the auto-generated credentials** — printed once at `drop add`; only the hash is stored.
- **Use `drop logs <name> -f`** to follow a misbehaving app's stdout/stderr.
- **`drop add ... --name X`** is unique; second call with same name fails fast.
