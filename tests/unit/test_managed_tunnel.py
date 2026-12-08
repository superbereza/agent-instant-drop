"""Unit tests for the managed named-tunnel marker (~/.drop/managed_tunnel).

The marker's presence means a stable external named Cloudflare tunnel
(e.g. drop.powrd.cc) is managed OUTSIDE drop: its URL is the authoritative
external base, and drop must not spawn/rotate a quick tunnel.
"""

from drop import cli, server, utils

QUICK = "https://armor-appeared.trycloudflare.com"
DOMAIN = "https://drop.powrd.cc"


def test_managed_tunnel_url_absent(drop_home):
    assert utils.managed_tunnel_url() is None


def test_managed_tunnel_url_present(drop_home):
    (drop_home / "managed_tunnel").write_text("https://drop.powrd.cc\n")
    assert utils.managed_tunnel_url() == "https://drop.powrd.cc"


def test_managed_tunnel_url_blank_is_none(drop_home):
    (drop_home / "managed_tunnel").write_text("   \n")
    assert utils.managed_tunnel_url() is None


def test_managed_tunnel_url_strips_trailing_slash(drop_home):
    (drop_home / "managed_tunnel").write_text("https://drop.powrd.cc/\n")
    assert utils.managed_tunnel_url() == "https://drop.powrd.cc"


# ---- external base resolvers prefer the managed URL over the quick tunnel ----

def test_cli_external_base_prefers_managed(drop_home):
    (drop_home / "tunnel.json").write_text('{"url": "%s", "pid": 1}' % QUICK)
    (drop_home / "managed_tunnel").write_text(DOMAIN + "\n")
    assert cli._external_base_url() == DOMAIN


def test_server_external_base_prefers_managed(drop_home):
    (drop_home / "tunnel.json").write_text('{"url": "%s"}' % QUICK)
    (drop_home / "managed_tunnel").write_text(DOMAIN + "\n")
    assert server._external_base() == DOMAIN


def test_cli_external_base_falls_back_to_quick_without_managed(drop_home):
    (drop_home / "tunnel.json").write_text('{"url": "%s", "pid": 1}' % QUICK)
    assert cli._external_base_url() == QUICK


def test_server_external_base_falls_back_to_quick_without_managed(drop_home):
    (drop_home / "tunnel.json").write_text('{"url": "%s"}' % QUICK)
    assert server._external_base() == QUICK


def test_static_tailnet_base_unchanged_by_managed(drop_home):
    # The dashboard/tailnet base must NOT be hijacked by the managed external URL.
    tailnet = "https://dev-server-ufo-india.taildc03f0.ts.net:9443"
    (drop_home / "base_url").write_text(tailnet + "\n")
    (drop_home / "managed_tunnel").write_text(DOMAIN + "\n")
    result = cli._static_base_url()
    assert result[0] == tailnet
