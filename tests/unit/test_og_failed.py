"""The /_og negative-render cache (server._og_failed) must stay bounded: a
long-running server that publishes many transient --public pages whose thumb
never renders would otherwise leak one dict entry per page forever."""

import time

from drop import server


def test_og_mark_failed_prunes_expired_entries():
    server._og_failed.clear()
    now = time.monotonic()
    # An entry older than the retry window is dead weight (the guard no longer
    # blocks on it) — recording a new failure prunes it.
    server._og_failed["stale"] = now - server._OG_RETRY_SEC - 1.0
    server._og_mark_failed("fresh", now)
    assert "fresh" in server._og_failed
    assert "stale" not in server._og_failed


def test_og_mark_failed_keeps_live_entries():
    server._og_failed.clear()
    now = time.monotonic()
    server._og_failed["recent"] = now - 1.0        # still within the window
    server._og_mark_failed("fresh", now)
    assert server._og_failed["recent"] == now - 1.0
    assert "fresh" in server._og_failed


def test_og_mark_failed_is_bounded_under_churn():
    server._og_failed.clear()
    now = time.monotonic()
    for i in range(5000):
        server._og_mark_failed(f"p{i}", now)
    assert len(server._og_failed) <= server._OG_FAILED_MAX
