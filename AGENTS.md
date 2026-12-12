# agent-instant-drop — agent guide

Publish any **file, folder, or running app** to an **HTTPS link** (tailnet, or a
Cloudflare tunnel for external shares) so you can hand it to your human. Static
pages are tailnet-only unless you share them out; external shares are
password-protected. Built for AI agents.

The same capability is wired up for several coding agents from one source:

- **Claude Code / Cursor / Codex** — load the skill at [`skills/drop/SKILL.md`](skills/drop/SKILL.md)
  (auto-discovered via `.claude-plugin/`, `.cursor-plugin/`, `.codex-plugin/`).
- **Gemini** — reads this file (`gemini-extension.json` → `contextFileName: AGENTS.md`).
- Full, authoritative usage: [`skills/drop/SKILL.md`](skills/drop/SKILL.md).

## Invoking the CLI

Call `drop` directly. The launcher builds its own venv on first run — no setup step.
Tunnels also need `cloudflared` (+ a systemd service on Linux): run `drop-install-env`
once (it sets them up under the stable `~/.drop/`, surviving plugin updates);
`drop-uninstall-env` tears it all down (service, cloudflared, venvs).

## Cheat sheet

```bash
drop start                              # start the server (once)
drop add ./report.html                  # publish a file (tailnet-only, no password)
drop add ./report.html --external       # share it out: tunnel link + auto-password
drop add ./report.html --public         # external link, no password (explicit)
drop add ./dist/                        # publish a folder
drop add ./bin --run "app --port 7777" --port 7777   # publish a running app + basic auth
drop list                               # list published pages
drop tunnel claim                       # claim a magic stable domain: <adjective>-drop.powrd.cc + tunnel + service + pin
drop tunnel release                     # tear it all down (service + DNS CNAME + tunnel + pin)
# → external shares become https://<magic>-drop.powrd.cc/p/<id>/ (vs a random *.trycloudflare.com)
# needs ~/.cloudflared/cert.pem once (cloudflared tunnel login). drop tunnel url <URL> pins by hand.
drop gallery on                         # dashboard becomes a preview grid of all links (list/preview toggle)
# → gallery cards show static thumbnails: images/PDFs render with no browser (PyMuPDF);
#   HTML/decks/folders/apps need a one-time `drop-install-browser` (headless chromium).
drop gallery warm                       # (re)build the thumbnail cache now (--force to rebuild all)
drop-install-browser                    # install headless chromium so HTML pages get thumbnails too
drop index-path --random                # move the dashboard off / to a secret path (/ → 404)
drop index-otp --on                     # enrol a master TOTP: show QR + otpauth:// (1Password/Google Auth)
# → dashboard becomes reachable over the tunnel behind a 6-digit code, and a
#   valid code opens ANY shared page (owner-bypass). `--off` disables; no flag
#   prints state. Also toggle it from the tailnet dashboard's "External access
#   (OTP)" control. Code login sets a 7-day cookie. OTP off ⇒ dashboard stays
#   tailnet-only (404 over the tunnel). Management + download stay tailnet-only.
# Share menu (page pill's Share button, and the gallery card/list ⋯ overflow):
# copy links, publish externally with/without a password, show & copy the
# password, close sharing — tailnet-only, no CLI needed. Drives /_share/<id>.
# On a dashboard card/row, Delete is its own trash icon (two-click confirm);
# Download lives in the ⋯ menu. On a served page the pills give back + ↓ + Share.
# Markdown: a .md/.markdown page renders as a themed HTML page automatically
# (```mermaid fenced blocks render as diagrams — flowcharts, sequence, etc.)
# (no HTML rewrite); Download still gives the raw .md.
# PDF/image/other: wrapped in a thin HTML shell with the pills (PDF → native
# viewer in an <iframe> via ?raw=1, Range-preserved, fast). Download (↓ pill /
# card ⋯ / /_download/<id>) serves the real file. Over the tunnel: streamed as-is.
# Download icon (↓, next to Share): file → downloads the file, folder → a .zip,
# apps none; tailnet-only /_download/<id>. Dashboard sorts by date (Newest/Oldest,
# ?sort=). Dashboard + injected bar follow the browser/OS dark theme; the bar also
# adapts to the host page's background.
drop unfurl                             # UA tally of external hits on --public pages (--reset clears)
# → a --public page unfurls into a link-preview card (og:title/description/image)
#   for known crawler UAs over the tunnel; humans get the real bytes. /_og/<id>.png
#   = its public thumbnail (public pages only).
drop logs <name>                        # tail an app's log
drop stop <name>                        # stop one running app
drop remove <id>                        # remove a page
drop stop                               # stop the server
```

Static pages are **tailnet-only by default** (no password; the server 404s any
request that arrives over the public tunnel). Pass `--external` to share one out
(tunnel link + auto-password), or `--public` for an external link with no
password. **No password ⇒ not reachable from the internet.** The page password
**guards the public tunnel only** — over your tailnet an `--external` page opens
without it (the login form appears only over the tunnel). Apps keep basic
auth by default. Read the skill for the full command set, options, and details.
## Maintainer note

Changing a skill or its payload? It reaches installed plugins **only after a release** —
`scripts/bump.sh <v>` → commit → tag `vX.Y.Z` → GitHub release → `/plugin update`. A commit on
`main` alone propagates nothing (Claude/Codex cache plugins by version string). Full rule and the
MAJOR/MINOR/PATCH guidance: the `skill-builder` skill, §7.
