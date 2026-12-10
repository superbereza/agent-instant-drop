"""Manifest matching + safe_path utilities for drop.

A directory page must include a `.drop-publish` manifest listing
allowed file patterns. `safe_path` enforces both path-traversal safety
and manifest membership.
"""

import fnmatch
import re
from pathlib import Path


MANIFEST_FILE = ".drop-publish"


def is_env_file(name: str) -> bool:
    """Treat .env / .env.* / .envrc as secret, except .env.example."""
    lowered = name.lower()
    if lowered == ".env.example":
        return False
    if lowered == ".envrc":  # direnv — commonly holds secrets
        return True
    if lowered == ".env" or lowered.startswith(".env."):
        return True
    return False


def load_manifest(directory: Path) -> list[str] | None:
    """Read patterns from `<directory>/.drop-publish`.

    Returns None if the manifest file is missing. Empty lines and lines
    starting with `#` are ignored.
    """
    path = directory / MANIFEST_FILE
    if not path.exists():
        return None
    try:
        raw = path.read_text().splitlines()
    except OSError:
        return None
    return [line.strip() for line in raw if line.strip() and not line.strip().startswith("#")]


def _is_hidden(relative_path: str) -> bool:
    """True for paths that are NEVER published whatever the manifest says: a
    dot-prefixed *directory* component (`.git/`, `.ssh/`, `.github/`) or the
    manifest file itself. A leaf dotfile that is not the manifest (e.g.
    `.env.example`) is allowed — real env files are blocked separately by
    `is_env_file`. This keeps a greedy pattern from sweeping in VCS metadata
    or `.drop-publish`."""
    parts = [p for p in relative_path.split("/") if p]
    if not parts:
        return False
    if parts[-1] == MANIFEST_FILE:
        return True
    return any(part.startswith(".") for part in parts[:-1])


def _glob_to_regex(pattern: str) -> re.Pattern:
    """Translate a manifest glob to an anchored regex. `**` crosses directory
    boundaries (`**/*.html` = any-depth .html; trailing `/**` also matches the
    bare dir); a single `*`/`?` does not cross `/`."""
    out, i, n = [], 0, len(pattern)
    while i < n:
        if pattern[i:i + 4] == "/**/":
            out.append("/(?:.*/)?")        # dir, then any depth
            i += 4
        elif pattern[i:i + 3] == "/**" and i + 3 == n:
            out.append("(?:/.*)?")         # trailing /** → the dir and all under it
            i += 3
        elif pattern[i:i + 3] == "**/":
            out.append("(?:.*/)?")         # any number of leading dirs, incl none
            i += 3
        elif pattern[i:i + 2] == "**":
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")            # single segment — does not cross '/'
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def matches_manifest(relative_path: str, patterns: list[str]) -> bool:
    """Check if `relative_path` matches any pattern in `patterns`.

    Semantics:
      - `**`            recursive: crosses `/` (bare `**` matches every file;
                        `**/*.html` matches `*.html` at any depth; the suffix
                        after `**` IS enforced).
      - `*.html`        single-segment glob: same-depth only, does NOT cross `/`.
      - `dir` / `dir/`  directory prefix: matches everything beneath it.

    Dot-prefixed paths (`.git/…`, the manifest file, env files) are never a
    match — see `_is_hidden`.
    """
    if _is_hidden(relative_path):
        return False
    for pattern in patterns:
        p = pattern.strip()
        if not p:
            continue
        if "*" in p or "?" in p:
            if _glob_to_regex(p).match(relative_path):
                return True
        elif relative_path == p or relative_path.startswith(p.rstrip("/") + "/"):
            return True
    return False


def iter_published(directory: Path) -> list[str]:
    """Sorted POSIX relative paths of files under `directory` that the manifest
    publishes (env files and the manifest file itself excluded). Empty when the
    directory has no `.drop-publish` manifest. Used to build a folder download zip.
    """
    patterns = load_manifest(directory)
    if patterns is None:
        return []
    out: list[str] = []
    for path in directory.rglob("*"):
        if not path.is_file():
            continue
        name = path.name
        if name == MANIFEST_FILE or is_env_file(name):
            continue
        rel = path.relative_to(directory).as_posix()
        if matches_manifest(rel, patterns):
            out.append(rel)
    return sorted(out)


def safe_path(base: Path, requested: str, manifest: list[str] | None = None) -> Path | None:
    """Resolve `requested` under `base`, returning None for any unsafe path.

    Unsafe = traversal escape, symlink escape, .env file, or (if manifest
    is provided) not matching any pattern.
    """
    try:
        base_resolved = base.resolve()
        full_path = (base_resolved / requested).resolve()

        # full_path is already fully resolved, so any symlink (including
        # intermediate components) has been followed; the is_relative_to check
        # above is what catches an escape past `base`, symlinked or not.
        if not full_path.is_relative_to(base_resolved):
            return None

        if is_env_file(full_path.name):
            return None

        rel = full_path.relative_to(base_resolved).as_posix()
        if _is_hidden(rel):
            return None  # .git/, .drop-publish, dotfiles — never served

        if manifest is not None:
            if not matches_manifest(rel, manifest):
                return None

        return full_path
    except (OSError, ValueError):
        return None
