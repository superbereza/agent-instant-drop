"""The Share-menu asset embeds a <script>. A syntax error there silently kills
every handler (⋯ / share / trash stop working). Parse it with node to catch
that — e.g. an SVG with single-quoted attrs injected into a single-quoted JS
string literal, which terminates the string early."""

import re
import shutil
import subprocess

import pytest

from drop import server


def _script_body() -> str:
    m = re.search(r"<script>(.*)</script>", server._SHARE_ASSET, re.DOTALL)
    assert m, "share asset must contain a <script> block"
    return m.group(1)


def _otp_control_body() -> str:
    m = re.search(r"<script>(.*)</script>", server._OTP_CONTROL, re.DOTALL)
    assert m, "OTP control must contain a <script> block"
    return m.group(1)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_share_asset_script_parses(tmp_path):
    js = tmp_path / "asset.js"
    js.write_text(_script_body(), encoding="utf-8")
    r = subprocess.run(["node", "--check", str(js)],
                       capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, f"share-asset JS has a syntax error:\n{r.stderr}"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_otp_control_script_parses(tmp_path):
    js = tmp_path / "otp.js"
    js.write_text(_otp_control_body(), encoding="utf-8")
    r = subprocess.run(["node", "--check", str(js)],
                       capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, f"OTP-control JS has a syntax error:\n{r.stderr}"
