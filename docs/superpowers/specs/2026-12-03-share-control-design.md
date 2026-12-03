# Share control for drop pages — design

**Date:** 2026-12-03 · **Status:** approved look (mockup signed off), building

## Intent / why
Today sharing a drop page externally (adding a password / making it public / starting
the tunnel) is CLI-only, and the per-page `← drop` bar has no actions. The owner wants to
manage a page's exposure **from the page itself and from the dashboard**, without the CLI:
copy links, publish externally (with or without a password), see & copy the password,
close sharing, and delete — all from one small menu.

## Goals
- A **Share** control in three places, driven by one renderer so they're identical:
  1. the injected top bar of every served page (right side; `← drop` stays left),
  2. each **gallery card**,
  3. each **list row**.
- A popover menu reflecting the page's current access state and offering transitions:
  - **A — tailnet-only:** copy tailnet link · Опубликовать с паролем (→B) · Опубликовать публично (→C) · Удалить.
  - **B — password:** external link + **password shown & copyable** · ↻ перевыпустить пароль · Сделать публичной (→C) · Закрыть доступ наружу (→A) · copy tailnet link · Удалить.
  - **C — public:** external link + "открыто всем" caution · Включить пароль (→B) · Закрыть доступ наружу (→A) · copy tailnet link · Удалить.
- Show & copy the **current** password (needs cleartext storage — see below).

## Non-goals / anti-goals
- Not reachable or operable over the public tunnel — the control, the endpoint, and
  especially the cleartext password are **tailnet-only**. Leaking any of these externally
  is a failure.
- No new auth model for page viewing; the existing cookie-login / tailnet gate is untouched.
- Not a stable/named tunnel — external URLs remain the existing (possibly ephemeral)
  cloudflared quick-tunnel base unless `DROP_PUBLIC_URL`/`base_url` is set.

## Constraints
- Server runs from `~/.drop/venv`; a release doesn't activate until installed there +
  `systemctl --user restart drop` (established pattern).
- Bash/tests: inline Flask-test-client smoke here; full suite on CI/Hetzner.

## Approaches considered
- **(A, chosen) One tailnet-only JSON endpoint + one shared popover component.** A new
  `POST /_share/<id>` (and `GET` for current state) mutates the page and ensures the
  tunnel; a single `buildPop(state)` JS/CSS blob is injected into the page bar and reused
  by the dashboard (gallery + list). Matches the mockup exactly.
- **(B) CLI-only, no server endpoint** — rejected: defeats the "from the page" goal.
- **(C) Separate endpoints per action** — rejected: more routes, same security surface;
  one endpoint with an `action` field is simpler to gate and test.

## The how (decided)
### Storage (`storage.py`)
- Add `password: str = ""` to `Page` (cleartext, **display-only**); `_page_from_dict`
  reads `d.get("password","")`. Keep `password_hash` for the verify path (auth unchanged).
- Everywhere a password is set (`add`, `update`, share endpoint) write **both** `password`
  (raw) and `password_hash`. Legacy pages have hash only → popover shows "пароль задан
  ранее, не раскрывается" + Перевыпустить; after one rotation it's revealable.
- **Accepted tradeoff:** page passwords now sit in cleartext in `~/.drop/pages.json` (and
  its backups). For drop's threat model (share tokens to static pages; a file-reader
  already owns the box) this is acceptable; the raw password is never sent over the tunnel.

### Endpoint (`server.py`), tailnet-only (`_request_is_external()` → 404)
`GET /_share/<id>` → `{state, tailnet_url, external_url?, password?}` to populate the menu.
`POST /_share/<id>` with `{action}`:
- `publish_password` / `enable_password` → gen raw pw, set password+hash, is_public=False, ensure tunnel → `{state:"B", external_url, password}`.
- `publish_public` / `make_public` → is_public=True, clear password+hash, ensure tunnel → `{state:"C", external_url}`.
- `rotate_password` → new pw (state B) → `{password, external_url}`.
- `unshare` → clear password+hash, is_public=False → `{state:"A"}`.
- `delete` → `storage.remove_page(id)` → `{deleted:true}`.
Return a clear error if external sharing can't be enabled (no tunnel / can't start) so the
UI can say "внешний доступ недоступен".

### Tunnel ensure
Reuse `lifecycle.tunnel` + `_external_base_url` to make the static cloudflared tunnel live
and resolve the external base, then build `<base>/p/<id>/<name>/`. **Builder: this is the
trickiest part** — ensuring/awaiting the quick-tunnel from inside the Flask process; if it
can't be made reliable synchronously, fall back to returning the URL once the recorded
tunnel is up and surfacing "tunnel starting" otherwise.

### UI
- Factor the mockup's popover CSS+JS into one blob. Inject it (with the Share button) into
  the page bar in `_inject_back_bar`'s path, and include the same blob + controls in
  `_render_gallery` (card ⋯) and `_list_items` (row ⋯). All call `/_share/<id>`.
- **All UI labels in English** (owner's call, 2026-12-03). Apple/macOS-menu look
  from the approved mockup: grayscale + one blue accent + red for destructive/public,
  system font, translucent, compact (248px).

### My calls on the 4 open micro-questions
1. Keep the single **blue** primary action. 2. Keep **neutral-gray** row hover. 3. Keep the
**understated** public warning (red label + subtitle, no banner). 4. **Add a lightweight
inline confirm** for Удалить (two-tap "точно удалить?") since the bar is on every page and
delete is irreversible.

## Left to the builder
- Exact `/_share` request/response shapes and error payloads; wiring the ensure-tunnel path;
  factoring the shared popover blob; tests (endpoint tailnet-only, each transition, cleartext
  password never in a tunnel response, delete, legacy-page no-reveal); docs (SKILL/AGENTS);
  version bump + release + activate in `~/.drop/venv`.
