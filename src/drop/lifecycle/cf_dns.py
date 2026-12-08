"""Cloudflare DNS CNAME deletion via the credentials embedded in cert.pem.

`cloudflared tunnel route dns` *creates* a CNAME but has no delete verb, so
`drop tunnel release` would otherwise leave a dangling record. The
``~/.cloudflared/cert.pem`` is an ``ARGO TUNNEL TOKEN`` PEM whose base64 body is
JSON with a zone-scoped CF ``apiToken`` + ``zoneID`` — exactly what we need to
delete the record cleanly. Uses only stdlib urllib (no new deps). The token is
never logged.
"""

import base64
import json
import re
import urllib.error
import urllib.request
from pathlib import Path

_API_BASE = "https://api.cloudflare.com/client/v4"


def credentials(cert_path) -> tuple[str, str]:
    """Return (zone_id, api_token) parsed from an ARGO TUNNEL TOKEN cert.pem."""
    raw = Path(cert_path).read_text()
    m = re.search(r"BEGIN ARGO TUNNEL TOKEN-----(.+?)-----END", raw, re.S)
    if not m:
        raise ValueError(f"{cert_path}: not an ARGO TUNNEL TOKEN cert")
    data = json.loads(base64.b64decode("".join(m.group(1).split())))
    token = data.get("apiToken")
    zone = data.get("zoneID")
    if not token or not zone:
        raise ValueError(f"{cert_path}: no apiToken/zoneID in cert token")
    return zone, token


def _api(method: str, url: str, token: str, payload=None):
    """One CF API call → parsed JSON (raises on transport error)."""
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode())


def delete_cname(fqdn: str, zone_id: str, api_token: str) -> bool:
    """Delete the CNAME record for `fqdn` in `zone_id`. Idempotent: a missing
    record counts as success. Returns True on success."""
    q = f"{_API_BASE}/zones/{zone_id}/dns_records?type=CNAME&name={fqdn}"
    found = _api("GET", q, api_token)
    records = (found or {}).get("result") or []
    if not records:
        return True
    ok = True
    for rec in records:
        rid = rec.get("id")
        if not rid:
            continue
        res = _api("DELETE", f"{_API_BASE}/zones/{zone_id}/dns_records/{rid}",
                   api_token)
        ok = ok and bool((res or {}).get("success", True))
    return ok
