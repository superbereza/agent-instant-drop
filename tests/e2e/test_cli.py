"""End-to-end tests for drop CLI — drives `drop` via subprocess.run.

Each test sets DROP_HOME to an isolated tmp dir so state is contained.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

DROP = sys.executable, "-m", "drop.cli"


def _drop(*args, drop_home: Path, expect_ok: bool = True):
    env = {**os.environ, "DROP_HOME": str(drop_home)}
    # Every e2e fixture lives under tmp_path (the OS temp dir) by construction,
    # so each `add` here is the deliberate --allow-tmp override case. Inject the
    # flag (unless a test passes its own) so the ephemeral-source guard doesn't
    # mask what these tests actually check. The guard's own refusal is covered
    # by test_add_refuses_tmp_source_without_allow below.
    args = list(args)
    if args and args[0] == "add" and "--allow-tmp" not in args:
        args.append("--allow-tmp")
    p = subprocess.run([*DROP, *args], capture_output=True, text=True, env=env, timeout=20)
    if expect_ok and p.returncode != 0:
        raise AssertionError(
            f"drop {args} failed: rc={p.returncode}\nstdout={p.stdout}\nstderr={p.stderr}"
        )
    return p


# Basic dispatch

@pytest.mark.e2e
def test_help_works(drop_home):
    p = _drop("--help", drop_home=drop_home)
    assert "drop" in p.stdout.lower()
    assert "add" in p.stdout
    assert "start" in p.stdout


@pytest.mark.e2e
def test_status_no_pages(drop_home):
    p = _drop("status", drop_home=drop_home)
    assert p.returncode == 0


@pytest.mark.e2e
def test_list_no_pages(drop_home):
    p = _drop("list", drop_home=drop_home)
    assert p.returncode == 0


@pytest.mark.e2e
def test_add_refuses_tmp_source_without_allow(drop_home, tmp_path):
    # Publishing from a temp dir without --allow-tmp is refused (the link would
    # 404 after the next reboot). Call drop directly — _drop injects the flag.
    f = tmp_path / "scratch.html"
    f.write_text("<h1>hi</h1>")
    env = {**os.environ, "DROP_HOME": str(drop_home)}
    p = subprocess.run([*DROP, "add", str(f)], capture_output=True, text=True,
                       env=env, timeout=20)
    assert p.returncode == 1
    assert "--allow-tmp" in p.stderr
    assert "temporary" in p.stderr.lower() or "reboot" in p.stderr.lower()


# add — static page (tailnet-only, no password by default)

@pytest.mark.e2e
def test_add_static_default_is_tailnet_only_no_password(drop_home, tmp_path):
    f = tmp_path / "report.html"
    f.write_text("<h1>x</h1>")
    p = _drop("add", str(f), drop_home=drop_home)
    assert "Published:" in p.stdout
    assert "Password:" not in p.stdout
    assert "tailnet-only" in p.stdout


@pytest.mark.e2e
def test_add_static_external_gets_password(drop_home, tmp_path):
    f = tmp_path / "report.html"
    f.write_text("<h1>x</h1>")
    p = _drop("add", str(f), "--external", drop_home=drop_home)
    assert "Published:" in p.stdout
    assert "Password:" in p.stdout


@pytest.mark.e2e
def test_add_external_rejected_for_apps(drop_home, tmp_path):
    f = tmp_path / "app.py"
    f.write_text("x")
    p = _drop("add", str(f), "--run", "python app.py", "--port", "7777",
              "--external", drop_home=drop_home, expect_ok=False)
    assert p.returncode != 0
    assert "--external" in (p.stdout + p.stderr)


@pytest.mark.e2e
def test_gallery_toggle(drop_home):
    assert "off" in _drop("gallery", drop_home=drop_home).stdout.lower()
    on = _drop("gallery", "on", drop_home=drop_home)
    assert "enabled" in on.stdout.lower()
    assert (drop_home / "gallery.on").exists()
    assert "on" in _drop("gallery", "status", drop_home=drop_home).stdout.lower()
    _drop("gallery", "off", drop_home=drop_home)
    assert not (drop_home / "gallery.on").exists()


@pytest.mark.e2e
def test_add_password_persists_cleartext_and_hash(drop_home, tmp_path):
    import json
    f = tmp_path / "r.html"
    f.write_text("<h1>x</h1>")
    _drop("add", str(f), "--password", "mysecret", "--name", "pw-page", drop_home=drop_home)
    raw = json.loads((drop_home / "pages.json").read_text())
    pg = next(p for p in raw["pages"].values() if p["name"] == "pw-page")
    assert pg["password"] == "mysecret"
    assert pg["password_hash"] and pg["password_hash"] != "mysecret"


@pytest.mark.e2e
def test_update_password_persists_cleartext(drop_home, tmp_path):
    import json
    f = tmp_path / "r.html"
    f.write_text("<h1>x</h1>")
    p1 = _drop("add", str(f), "--name", "upd-pw", drop_home=drop_home)
    pid = [ln for ln in p1.stdout.splitlines() if "Published:" in ln][0].split("/p/")[1].split("/")[0]
    _drop("update", pid, "--password", "rotated1", drop_home=drop_home)
    raw = json.loads((drop_home / "pages.json").read_text())
    assert raw["pages"][pid]["password"] == "rotated1"


@pytest.mark.e2e
def test_index_path_set_show_clear(drop_home):
    # default: no secret path
    assert "no secret path" in _drop("index-path", drop_home=drop_home).stdout.lower()
    # set
    s = _drop("index-path", "dash-abc", drop_home=drop_home)
    assert "/dash-abc/" in s.stdout
    assert (drop_home / "index_path").read_text().strip() == "dash-abc"
    # show reflects it
    assert "/dash-abc/" in _drop("index-path", drop_home=drop_home).stdout
    # reject a multi-segment value
    bad = _drop("index-path", "a/b", drop_home=drop_home, expect_ok=False)
    assert bad.returncode != 0
    # clear
    _drop("index-path", "--clear", drop_home=drop_home)
    assert not (drop_home / "index_path").exists()


@pytest.mark.e2e
def test_add_no_back_bar_persists(drop_home, tmp_path):
    import json
    f = tmp_path / "r.html"
    f.write_text("<h1>x</h1>")
    _drop("add", str(f), "--no-back-bar", "--name", "nbb", drop_home=drop_home)
    raw = json.loads((drop_home / "pages.json").read_text())
    pg = next(p for p in raw["pages"].values() if p["name"] == "nbb")
    assert pg["back_bar"] is False


@pytest.mark.e2e
def test_add_static_public(drop_home, tmp_path):
    f = tmp_path / "report.html"
    f.write_text("<h1>x</h1>")
    p = _drop("add", str(f), "--public", drop_home=drop_home)
    assert "Published:" in p.stdout
    assert "Password:" not in p.stdout


@pytest.mark.e2e
def test_add_static_custom_password(drop_home, tmp_path):
    f = tmp_path / "report.html"
    f.write_text("<h1>x</h1>")
    p = _drop("add", str(f), "--password", "mysecret", drop_home=drop_home)
    assert "mysecret" in p.stdout


# add — app

@pytest.mark.e2e
def test_add_app_auto_auth(drop_home, tmp_path):
    f = tmp_path / "app.py"
    f.write_text("# stub")
    p = _drop("add", str(f), "--run", "true", "--port", "9001",
              "--name", "test-app", drop_home=drop_home)
    assert "App registered" in p.stdout
    assert "Auth: basic" in p.stdout
    assert "drop / " in p.stdout  # auto-generated credentials


@pytest.mark.e2e
def test_add_app_public(drop_home, tmp_path):
    f = tmp_path / "app.py"
    f.write_text("# stub")
    p = _drop("add", str(f), "--run", "true", "--port", "9002",
              "--name", "test-pub", "--public", drop_home=drop_home)
    assert "App registered" in p.stdout
    assert "Auth:" not in p.stdout


@pytest.mark.e2e
def test_add_app_with_rewrite_host(drop_home, tmp_path):
    f = tmp_path / "app.py"
    f.write_text("# stub")
    p = _drop("add", str(f), "--run", "true", "--port", "9003",
              "--name", "test-rh", "--rewrite-host", drop_home=drop_home)
    assert "App registered" in p.stdout


# add — validation

@pytest.mark.e2e
def test_add_duplicate_name_refused(drop_home, tmp_path):
    f = tmp_path / "app.py"; f.write_text("# stub")
    _drop("add", str(f), "--run", "true", "--port", "9010",
          "--name", "dup", drop_home=drop_home)
    p = _drop("add", str(f), "--run", "true", "--port", "9011",
              "--name", "dup", drop_home=drop_home, expect_ok=False)
    assert p.returncode != 0
    assert "already exists" in (p.stderr + p.stdout).lower()


@pytest.mark.e2e
def test_add_same_source_dedupes(drop_home, tmp_path):
    f = tmp_path / "report.html"
    f.write_text("<h1>x</h1>")
    p1 = _drop("add", str(f), drop_home=drop_home)
    assert "Published:" in p1.stdout
    p2 = _drop("add", str(f), drop_home=drop_home)
    assert "Already published (same source)" in p2.stdout
    # exactly one page registered, not two
    st = _drop("status", drop_home=drop_home)
    assert "Pages:    1 registered" in st.stdout


@pytest.mark.e2e
def test_add_new_forces_fresh(drop_home, tmp_path):
    f = tmp_path / "report.html"
    f.write_text("<h1>x</h1>")
    _drop("add", str(f), drop_home=drop_home)
    p2 = _drop("add", str(f), "--new", drop_home=drop_home)
    assert "Published:" in p2.stdout
    st = _drop("status", drop_home=drop_home)
    assert "Pages:    2 registered" in st.stdout


@pytest.mark.e2e
def test_update_rotates_password(drop_home, tmp_path):
    f = tmp_path / "report.html"
    f.write_text("<h1>x</h1>")
    p1 = _drop("add", str(f), drop_home=drop_home)
    pid = [ln for ln in p1.stdout.splitlines() if "Published:" in ln][0].split("/p/")[1].split("/")[0]
    p2 = _drop("update", pid, "--password", drop_home=drop_home)
    assert "Updated" in p2.stdout and "Password:" in p2.stdout


@pytest.mark.e2e
def test_doctor_runs(drop_home):
    p = _drop("doctor", drop_home=drop_home, expect_ok=False)  # rc may be 1 on multi-version PATH
    assert "drop on PATH" in p.stdout or "'drop' on PATH" in p.stdout


@pytest.mark.e2e
def test_add_auth_without_run_refused(drop_home, tmp_path):
    f = tmp_path / "x.html"; f.write_text("x")
    p = _drop("add", str(f), "--auth", "basic",
              drop_home=drop_home, expect_ok=False)
    assert p.returncode != 0


@pytest.mark.e2e
def test_add_rewrite_host_with_public_refused(drop_home, tmp_path):
    f = tmp_path / "app.py"; f.write_text("# stub")
    p = _drop("add", str(f), "--run", "true", "--port", "9020",
              "--name", "rhp", "--public", "--rewrite-host",
              drop_home=drop_home, expect_ok=False)
    assert p.returncode != 0


# list — shows registered pages

@pytest.mark.e2e
def test_list_after_add(drop_home, tmp_path):
    f = tmp_path / "report.html"
    f.write_text("<h1>x</h1>")
    _drop("add", str(f), "--public", "--name", "r1", drop_home=drop_home)
    p = _drop("list", "-a", drop_home=drop_home)
    assert "r1" in p.stdout


# remove

@pytest.mark.e2e
def test_remove_by_name(drop_home, tmp_path):
    f = tmp_path / "report.html"
    f.write_text("<h1>x</h1>")
    _drop("add", str(f), "--public", "--name", "rm-test", drop_home=drop_home)
    p = _drop("remove", "rm-test", drop_home=drop_home)
    assert p.returncode == 0
    # List no longer shows it
    p2 = _drop("list", "-a", drop_home=drop_home)
    assert "rm-test" not in p2.stdout


# start/stop app (no tunnel, no auth — fastest)

@pytest.mark.e2e
def test_start_stop_app_public(drop_home, tmp_path, free_port):
    f = tmp_path / "app.py"
    f.write_text("# stub")
    cmd = f"{sys.executable} -m http.server {free_port} --bind 127.0.0.1"
    _drop("add", str(f), "--run", cmd, "--port", str(free_port),
          "--name", "ss-test", "--public", drop_home=drop_home)
    p = _drop("start", "ss-test", "--no-tunnel", drop_home=drop_home)
    assert "App started" in p.stdout or "started" in p.stdout.lower()
    _drop("stop", "ss-test", drop_home=drop_home)


@pytest.mark.e2e
def test_logs_missing_app_returns_error(drop_home):
    p = _drop("logs", "nonexistent", drop_home=drop_home, expect_ok=False)
    assert p.returncode != 0


@pytest.mark.e2e
def test_logs_no_log_file_yet(drop_home, tmp_path):
    f = tmp_path / "x.py"; f.write_text("# stub")
    _drop("add", str(f), "--run", "true", "--port", "9100",
          "--name", "logsnone", "--public", drop_home=drop_home)
    # App never started → no log file
    p = _drop("logs", "logsnone", drop_home=drop_home, expect_ok=False)
    assert "no app log" in (p.stderr + p.stdout).lower()


@pytest.mark.e2e
def test_logs_reads_existing_log(drop_home, tmp_path):
    import json
    import re
    f = tmp_path / "x.py"; f.write_text("# stub")
    _drop("add", str(f), "--run", "true", "--port", "9101",
          "--name", "logshas", "--public", drop_home=drop_home)
    # Manually create a log file
    pages = subprocess.run(
        [*DROP, "list", "-a"],
        capture_output=True, text=True,
        env={**os.environ, "DROP_HOME": str(drop_home)},
    )
    # find page_id from list output
    m = re.search(r"\b([a-z0-9]{8,16})\b", pages.stdout)
    assert m
    page_id_short = m.group(1)
    # We need full page_id — read from pages.json
    raw = json.loads((drop_home / "pages.json").read_text())
    full_id = next(pid for pid, p in raw["pages"].items() if p["name"] == "logshas")
    log = drop_home / "logs" / f"{full_id}.app.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("hello from log\n")

    p = _drop("logs", "logshas", drop_home=drop_home)
    assert "hello from log" in p.stdout


# index-otp — master TOTP enrollment


@pytest.mark.e2e
def test_index_otp_on_prints_uri_and_status(drop_home):
    out = _drop("index-otp", "--on", drop_home=drop_home).stdout
    assert "otpauth://totp/" in out
    status = _drop("index-otp", drop_home=drop_home).stdout
    assert "on" in status.lower()
    assert "otpauth://totp/" in status


@pytest.mark.e2e
def test_index_otp_off(drop_home):
    _drop("index-otp", "--on", drop_home=drop_home)
    _drop("index-otp", "--off", drop_home=drop_home)
    assert "off" in _drop("index-otp", drop_home=drop_home).stdout.lower()


# gallery warm — prebuild thumbnails


def _make_png(path):
    import pymupdf
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 320, 240))
    pix.clear_with(180)
    pix.save(str(path))
    return path


@pytest.mark.e2e
def test_gallery_warm_builds_image_thumb(drop_home, tmp_path):
    img = _make_png(tmp_path / "pic.png")
    _drop("add", str(img), "--public", drop_home=drop_home)
    out = _drop("gallery", "warm", drop_home=drop_home).stdout
    assert "built" in out.lower()
    assert any((drop_home / "thumbs").glob("*.png"))
