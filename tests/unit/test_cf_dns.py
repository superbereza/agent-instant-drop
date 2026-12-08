"""Unit tests for cert-token parsing + DNS CNAME deletion."""

import base64
import json

from drop.lifecycle import cf_dns


def _fake_cert(tmp_path):
    body = base64.b64encode(json.dumps(
        {"zoneID": "z" * 32, "apiToken": "tok-secret", "accountID": "a" * 32}
    ).encode()).decode()
    p = tmp_path / "cert.pem"
    p.write_text("-----BEGIN ARGO TUNNEL TOKEN-----\n"
                 + body + "\n-----END ARGO TUNNEL TOKEN-----\n")
    return p


def test_credentials_parses_cert(tmp_path):
    zone, token = cf_dns.credentials(_fake_cert(tmp_path))
    assert zone == "z" * 32
    assert token == "tok-secret"


def test_credentials_missing_cert_raises(tmp_path):
    import pytest
    with pytest.raises(Exception):
        cf_dns.credentials(tmp_path / "nope.pem")


def test_delete_cname_gets_then_deletes(monkeypatch):
    calls = []

    def fake_api(method, url, token, payload=None):
        calls.append((method, url))
        if method == "GET":
            return {"result": [{"id": "rec123"}]}
        return {"success": True}

    monkeypatch.setattr(cf_dns, "_api", fake_api)
    ok = cf_dns.delete_cname("fabulous-drop.powrd.cc", "z" * 32, "tok")
    assert ok is True
    assert any(m == "GET" for m, _ in calls)
    assert any(m == "DELETE" and "rec123" in u for m, u in calls)


def test_delete_cname_no_record_is_ok(monkeypatch):
    monkeypatch.setattr(cf_dns, "_api",
                        lambda method, url, token, payload=None: {"result": []})
    # Nothing to delete → treated as success (idempotent).
    assert cf_dns.delete_cname("gone.powrd.cc", "z" * 32, "tok") is True
