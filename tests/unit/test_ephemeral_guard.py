"""`drop add` must refuse a source under a temporary directory (/tmp, …).

Agents stage scratch files in /tmp (e.g. /tmp/claude-*); drop serves from the
source path (it does not copy), so a page published from /tmp 404s on the next
reboot or tmp-cleanup. The guard makes the agent stop and ask the owner rather
than silently ship a disappearing link; the owner can override with --allow-tmp.
"""

import tempfile
from pathlib import Path
from types import SimpleNamespace

from drop import cli, storage


# ── _is_ephemeral: the pure predicate ──────────────────────────────────────

def test_is_ephemeral_true_for_temp_roots():
    for p in ("/tmp/x", "/tmp/claude-1000/foo/index.html", "/var/tmp/y",
              "/dev/shm/z", "/private/var/folders/ab/T/w", "/var/folders/ab/T/w"):
        assert cli._is_ephemeral(Path(p)) is True, p


def test_is_ephemeral_includes_the_actual_tmpdir(tmp_path):
    # pytest's tmp_path lives under the OS temp dir; the guard must catch it.
    assert str(tmp_path).startswith(str(Path(tempfile.gettempdir()).resolve()))
    assert cli._is_ephemeral(tmp_path / "scratch.html") is True


def test_is_ephemeral_false_for_durable_paths():
    for p in (str(Path.home() / "dev" / "x"), "/home/u/project/a.html",
              "/tmpfoo/x", "/var/www/site/index.html"):
        assert cli._is_ephemeral(Path(p)) is False, p


# ── wiring: cmd_add honours the guard ───────────────────────────────────────

def _add_args(path, **over):
    base = dict(path=str(path), allow_tmp=False, run=None, port=None, auth=None,
                public=False, external=False, password=None, rewrite_host=False,
                allow_side_door=False, new=False, base_url=None, name=None,
                desc=None, no_back_bar=False)
    base.update(over)
    return SimpleNamespace(**base)


def test_cmd_add_refuses_tmp_source(drop_home, tmp_path, capsys):
    f = tmp_path / "scratch.html"
    f.write_text("<h1>hi</h1>")
    rc = cli.cmd_add(_add_args(f))
    err = capsys.readouterr().err.lower()
    assert rc == 1
    assert "reboot" in err or "temporary" in err
    assert "--allow-tmp" in err
    # Nothing was published.
    assert len(storage.list_pages()) == 0


def test_cmd_add_allow_tmp_bypasses_guard(drop_home, tmp_path, capsys):
    f = tmp_path / "scratch.html"
    f.write_text("<h1>hi</h1>")
    rc = cli.cmd_add(_add_args(f, allow_tmp=True))
    # With the override it publishes (the guard did not fire).
    assert rc == 0
    assert len(storage.list_pages()) == 1
