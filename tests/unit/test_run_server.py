"""run_server should serve via waitress (a production WSGI server), not the
single-threaded Flask dev server that can hang and 502 the tunnel."""

from drop import server


def test_run_server_uses_waitress(monkeypatch):
    served = {}

    def fake_serve(app, **kw):
        served["app"] = app
        served.update(kw)
        served["waitress_called"] = True

    monkeypatch.setattr("waitress.serve", fake_serve)
    # Guard: if run_server still falls back to Flask's dev server, record it so
    # the assertion below fails loudly instead of the test blocking forever.
    monkeypatch.setattr(server.app, "run", lambda **kw: served.update(flask_run=True))

    server.run_server(port=12345, host="127.0.0.1")

    assert served.get("waitress_called") is True
    assert served.get("flask_run") is None
    assert served["app"] is server.app
    assert served["host"] == "127.0.0.1"
    assert served["port"] == 12345
