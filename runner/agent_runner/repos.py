"""The repositories a job may work in, read from the workspace manifest (`workspace.toml` at the workspace root).

Kinds `own`, `tooling`, `team` and `work` are listed, never `clone` (third-party code is read-only). A repository
under `work/` is listed only when the runner allows it (`allow_work`), and only folders that exist with a `.git`.
"""
from __future__ import annotations

import tomllib
from pathlib import Path

MANIFEST = "workspace.toml"
KINDS = ("own", "tooling", "team", "work")


class ManifestError(Exception):
    pass


def list_repos(root: Path, allow_work: tuple[Path, ...] = ()) -> list[dict]:
    manifest = root / MANIFEST
    if not manifest.is_file():
        return []
    try:
        data = tomllib.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as err:
        raise ManifestError(f"{MANIFEST} non leggibile: {err}") from err
    work = (root / "work").resolve()
    repos = []
    for entry in data.get("repo", []):
        if not isinstance(entry, dict) or entry.get("kind") not in KINDS or not isinstance(entry.get("path"), str):
            continue
        path = (root / entry["path"]).resolve()
        if root.resolve() not in path.parents or not (path / ".git").exists():
            continue
        if (path == work or work in path.parents) and path not in allow_work:
            continue
        repos.append({"path": entry["path"], "branch": entry.get("branch"), "kind": entry["kind"]})
    return sorted(repos, key=lambda repo: repo["path"])


def declared_branch(root: Path, repo: Path, allow_work: tuple[Path, ...] = ()) -> str | None:
    """The branch the manifest declares for the repository at `repo`, if it lists it and names one."""
    for entry in list_repos(root, allow_work):
        if (root / entry["path"]).resolve() == repo and isinstance(entry["branch"], str):
            return entry["branch"] or None
    return None
