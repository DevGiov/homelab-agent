"""Test per tools/handover.py senza rete, con remoti bare locali."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

HANDOVER_PATH = Path(__file__).resolve().parents[1] / "handover.py"
_spec = importlib.util.spec_from_file_location("handover", HANDOVER_PATH)
assert _spec is not None and _spec.loader is not None
handover = importlib.util.module_from_spec(_spec)
sys.modules["handover"] = handover
_spec.loader.exec_module(handover)


def _git(cwd: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        shell=False,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} in {cwd} failed: {proc.stderr or proc.stdout}")
    return proc


def _init_bare(path: Path, env: dict[str, str]) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, env, "init", "--bare")
    _git(path, env, "symbolic-ref", "HEAD", "refs/heads/main")
    return path


def _clone(bare: Path, dest: Path, env: dict[str, str]) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    _git(dest.parent, env, "clone", str(bare), dest.name)
    return dest


@pytest.fixture
def git_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    empty_cfg = tmp_path / "empty.gitconfig"
    empty_cfg.write_text("", encoding="utf-8")
    overrides = {
        "GIT_CONFIG_GLOBAL": str(empty_cfg),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "Test User",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test User",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }
    for key, value in overrides.items():
        monkeypatch.setenv(key, value)
    env = os.environ.copy()
    env.update(overrides)
    return env


class Sandbox:
    """Ambiente locale isolato con remoti bare e cloni per più macchine."""

    def __init__(self, root: Path, env: dict[str, str]) -> None:
        self.root = root
        self.env = env
        self.projects_bare = _init_bare(root / "remotes" / "projects.git", env)
        self.code_bare = _init_bare(root / "remotes" / "demo.git", env)

        # Seed del repository dei progetti
        seed_proj = root / "seed_projects"
        seed_proj.mkdir()
        _git(seed_proj, env, "init")
        _git(seed_proj, env, "symbolic-ref", "HEAD", "refs/heads/main")
        demo_dir = seed_proj / "demo"
        demo_dir.mkdir()
        (demo_dir / "README.md").write_text("# Progetto Demo\n\nDescrizione.\n", encoding="utf-8")
        (demo_dir / "brief.md").write_text("# Brief\n", encoding="utf-8")
        (demo_dir / "plan.md").write_text("# Piano\n", encoding="utf-8")
        _git(seed_proj, env, "add", "-A")
        _git(seed_proj, env, "commit", "-m", "seed projects")
        _git(seed_proj, env, "remote", "add", "origin", str(self.projects_bare))
        _git(seed_proj, env, "push", "-u", "origin", "main")

        # Seed del repository di codice
        seed_code = root / "seed_code"
        seed_code.mkdir()
        _git(seed_code, env, "init")
        _git(seed_code, env, "symbolic-ref", "HEAD", "refs/heads/main")
        (seed_code / "init.txt").write_text("base\n", encoding="utf-8")
        _git(seed_code, env, "add", "-A")
        _git(seed_code, env, "commit", "-m", "initial commit")
        _git(seed_code, env, "remote", "add", "origin", str(self.code_bare))
        _git(seed_code, env, "push", "-u", "origin", "main")

        self.initial_code_sha = _git(seed_code, env, "rev-parse", "HEAD").stdout.strip()
        self.pc1 = self.add_machine("pc1")

    def add_machine(self, name: str) -> dict[str, Path]:
        ws = self.root / f"ws_{name}"
        projects = _clone(self.projects_bare, ws / "projects", self.env)
        code = _clone(self.code_bare, ws / "progetti" / "demo", self.env)
        return {"workspace": ws, "projects": projects, "code": code}

    def run_cli(self, machine_name: str, machine: dict[str, Path], *args: str) -> int:
        return handover.main(
            [
                "--workspace",
                str(machine["workspace"]),
                "--projects-repo",
                "projects",
                "--machine",
                machine_name,
                *args,
            ]
        )


@pytest.fixture
def sandbox(tmp_path: Path, git_env: dict[str, str]) -> Sandbox:
    return Sandbox(tmp_path, git_env)


# ---------------------------------------------------------------------------
# Scheda e validazioni pure
# ---------------------------------------------------------------------------


def test_card_roundtrip_and_unknown_preservation() -> None:
    card = handover.Card(
        header={
            "repo": "progetti/esempio",
            "branch": "wip/studio/notifiche",
            "holder": "studio",
            "since": "2026-12-25T05:10:00+01:00",
            "updated": "2026-12-25T05:10:00+01:00",
            "updated_by": "studio",
            "chiave_ignota": "valore: con due punti",
        },
        preamble="# Titolo del progetto",
        sections=[
            ("Obiettivo", "Portare a termine la prova."),
            ("Stato", "Riga 1\n\nRiga 2\n```md\n## Non è una sezione\n```"),
            ("Prossimi passi", ""),
            ("Sezione extra", "Contenuto sconosciuto."),
            ("Storia", "- 2026-12-25 05:10, studio: lasciato su wip/studio/notifiche (abc1234)."),
        ],
    )

    rendered = handover.render(card)
    parsed = handover.parse(rendered)

    assert parsed == card
    assert list(parsed.header.keys()) == list(card.header.keys())
    assert [title for title, _ in parsed.sections] == [title for title, _ in card.sections]
    assert handover.render(parsed) == rendered


def test_card_without_header_and_crlf() -> None:
    raw = "# Senza testata\r\n\r\n## Stato\r\nin corso\r\n\r\n## Extra\r\nnota\r\n"
    parsed = handover.parse(raw)
    assert parsed.header == {}
    assert parsed.preamble == "# Senza testata"
    assert parsed.sections == [("Stato", "in corso"), ("Extra", "nota")]

    rendered = handover.render(parsed)
    assert not rendered.startswith("---")
    assert handover.parse(rendered) == parsed


def test_card_empty_roundtrip() -> None:
    empty = handover.Card()
    assert handover.render(empty) == ""
    assert handover.parse("") == empty


def test_machine_and_slug_validation(sandbox: Sandbox) -> None:
    assert handover.normalize_machine_name("My_PC.local") == "my-pc-local"
    assert handover.is_valid_name("studio-01")
    assert not handover.is_valid_name("Studio")
    assert not handover.is_valid_name("-bad")
    assert not handover.is_valid_name("a" * 64)

    code = sandbox.run_cli("pc1", sandbox.pc1, "leave", "Slug_Bad", "--repo", "progetti/demo", "--yes")
    assert code == 2


# ---------------------------------------------------------------------------
# leave / take / status
# ---------------------------------------------------------------------------


def test_leave_on_clean_main_creates_card_and_keeps_main_untouched(sandbox: Sandbox) -> None:
    code_repo = sandbox.pc1["code"]
    proj_repo = sandbox.pc1["projects"]

    rc = sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--repo", "progetti/demo", "--yes")
    assert rc == 0

    assert _git(code_repo, sandbox.env, "rev-parse", "main").stdout.strip() == sandbox.initial_code_sha
    assert _git(sandbox.code_bare, sandbox.env, "rev-parse", "main").stdout.strip() == sandbox.initial_code_sha
    assert _git(code_repo, sandbox.env, "symbolic-ref", "--short", "HEAD").stdout.strip() == "wip/pc1/demo"
    assert _git(sandbox.code_bare, sandbox.env, "rev-parse", "wip/pc1/demo").stdout.strip() == sandbox.initial_code_sha

    card_text = (proj_repo / "demo" / "scheda.md").read_text(encoding="utf-8")
    card = handover.parse(card_text)
    assert card.preamble == "# Progetto Demo"
    assert card.header["repo"] == "progetti/demo"
    assert card.header["branch"] == "wip/pc1/demo"
    assert card.header["holder"] == ""
    assert card.header["updated_by"] == "pc1"
    assert [title for title, _ in card.sections] == list(handover.STANDARD_SECTIONS)
    assert any("lasciato su wip/pc1/demo" in body for title, body in card.sections if title == "Storia")

    files = _git(proj_repo, sandbox.env, "show", "--name-only", "--pretty=format:", "HEAD").stdout.splitlines()
    assert files == ["demo/scheda.md"]


def test_a_project_born_on_another_machine_is_found_without_updating_by_hand(
    sandbox: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    pc2 = sandbox.add_machine("pc2")
    born = sandbox.pc1["projects"] / "nuovo"
    born.mkdir()
    (born / "README.md").write_text("# Nuovo\n", encoding="utf-8")
    _git(sandbox.pc1["projects"], sandbox.env, "add", "-A")
    _git(sandbox.pc1["projects"], sandbox.env, "commit", "-m", "nuovo progetto")
    _git(sandbox.pc1["projects"], sandbox.env, "push", "origin", "main")

    assert sandbox.run_cli("pc2", pc2, "leave", "nuovo", "--repo", "progetti/demo", "--yes") == 0
    capsys.readouterr()

    assert sandbox.run_cli("pc1", sandbox.pc1, "status") == 0
    assert "wip/pc2/nuovo" in capsys.readouterr().out
    assert sandbox.run_cli("pc1", sandbox.pc1, "take", "nuovo", "--yes") == 0


def test_take_finds_a_project_born_and_left_elsewhere(sandbox: Sandbox) -> None:
    pc2 = sandbox.add_machine("pc2")
    born = sandbox.pc1["projects"] / "nuovo"
    born.mkdir()
    (born / "README.md").write_text("# Nuovo\n", encoding="utf-8")
    _git(sandbox.pc1["projects"], sandbox.env, "add", "-A")
    _git(sandbox.pc1["projects"], sandbox.env, "commit", "-m", "nuovo progetto")
    assert sandbox.run_cli("pc1", sandbox.pc1, "leave", "nuovo", "--repo", "progetti/demo", "--yes") == 0

    assert sandbox.run_cli("pc2", pc2, "take", "nuovo", "--yes") == 0
    assert _git(pc2["code"], sandbox.env, "symbolic-ref", "--short", "HEAD").stdout.strip() == "wip/pc1/nuovo"


def test_status_without_the_remote_lists_the_local_copy_and_says_so(
    sandbox: Sandbox, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--repo", "progetti/demo", "--yes") == 0
    _git(sandbox.pc1["projects"], sandbox.env, "remote", "set-url", "origin", str(tmp_path / "manca"))
    capsys.readouterr()

    assert sandbox.run_cli("pc1", sandbox.pc1, "status") == 0

    shown = capsys.readouterr()
    assert "wip/pc1/demo" in shown.out and "copia locale" in shown.err
def _goal_of(sandbox: Sandbox) -> str:
    card = handover.parse((sandbox.pc1["projects"] / "demo" / "scheda.md").read_text(encoding="utf-8"))
    return dict(card.sections)["Obiettivo"]


def _write_project(sandbox: Sandbox, **files: str) -> None:
    repo = sandbox.pc1["projects"]
    for name, text in files.items():
        (repo / "demo" / f"{name}.md").write_text(text, encoding="utf-8")
    _git(repo, sandbox.env, "commit", "-am", "testi del progetto")
    _git(repo, sandbox.env, "push", "origin", "main")


def test_a_new_card_takes_the_goal_from_the_brief(sandbox: Sandbox) -> None:
    _write_project(sandbox, brief="# Brief\n\nScegliere un NAS.\n\nEntro gennaio.\n")

    assert sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--repo", "progetti/demo", "--yes") == 0

    assert _goal_of(sandbox) == "Scegliere un NAS.\n\nEntro gennaio."


def test_a_new_card_takes_the_goal_from_the_readme_when_the_brief_is_empty(sandbox: Sandbox) -> None:
    assert sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--repo", "progetti/demo", "--yes") == 0

    assert _goal_of(sandbox) == "Descrizione."


def test_headings_in_the_goal_do_not_become_sections_of_the_card(sandbox: Sandbox) -> None:
    _write_project(sandbox, brief="# Brief\n\nUn NAS.\n\n## Stato\n\nNon è lo stato della scheda.\n")

    assert sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--repo", "progetti/demo", "--yes") == 0

    card = handover.parse((sandbox.pc1["projects"] / "demo" / "scheda.md").read_text(encoding="utf-8"))
    assert [title for title, _ in card.sections] == list(handover.STANDARD_SECTIONS)
    assert dict(card.sections)["Stato"] == ""


def test_a_card_that_exists_keeps_its_goal(sandbox: Sandbox) -> None:
    assert sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--repo", "progetti/demo", "--yes") == 0
    _write_project(sandbox, brief="# Brief\n\nUn altro obiettivo.\n")

    assert sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--yes") == 0

    assert _goal_of(sandbox) == "Descrizione."


def test_leave_on_dirty_main_commits_on_wip_never_on_main(sandbox: Sandbox) -> None:
    code_repo = sandbox.pc1["code"]
    proj_repo = sandbox.pc1["projects"]
    (code_repo / "init.txt").write_text("base\nmodifica\n", encoding="utf-8")
    (code_repo / "extra.txt").write_text("nuovo\n", encoding="utf-8")

    rc = sandbox.run_cli(
        "pc1",
        sandbox.pc1,
        "leave",
        "demo",
        "--repo",
        "progetti/demo",
        "-m",
        "prima bozza",
        "--next",
        "aggiungere test",
        "--yes",
    )
    assert rc == 0

    assert _git(code_repo, sandbox.env, "rev-parse", "main").stdout.strip() == sandbox.initial_code_sha
    assert _git(sandbox.code_bare, sandbox.env, "rev-parse", "main").stdout.strip() == sandbox.initial_code_sha
    wip_sha = _git(code_repo, sandbox.env, "rev-parse", "wip/pc1/demo").stdout.strip()
    assert wip_sha != sandbox.initial_code_sha
    assert _git(sandbox.code_bare, sandbox.env, "rev-parse", "wip/pc1/demo").stdout.strip() == wip_sha
    assert _git(code_repo, sandbox.env, "log", "-1", "--pretty=%s").stdout.strip() == "prima bozza"

    card = handover.parse((proj_repo / "demo" / "scheda.md").read_text(encoding="utf-8"))
    sec = dict(card.sections)
    assert sec["Stato"] == "prima bozza"
    assert sec["Prossimi passi"] == "aggiungere test"
    assert card.header["holder"] == ""


def test_leave_twice_advances_same_wip_branch(sandbox: Sandbox) -> None:
    code_repo = sandbox.pc1["code"]
    proj_repo = sandbox.pc1["projects"]

    (code_repo / "a.txt").write_text("uno\n", encoding="utf-8")
    assert sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--repo", "progetti/demo", "--yes") == 0

    (code_repo / "b.txt").write_text("due\n", encoding="utf-8")
    assert sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "-m", "secondo giro", "--yes") == 0

    assert _git(code_repo, sandbox.env, "rev-parse", "main").stdout.strip() == sandbox.initial_code_sha
    count = _git(code_repo, sandbox.env, "rev-list", "--count", "main..wip/pc1/demo").stdout.strip()
    assert count == "2"

    card = handover.parse((proj_repo / "demo" / "scheda.md").read_text(encoding="utf-8"))
    storia = dict(card.sections)["Storia"]
    assert len(storia.splitlines()) == 2


def test_leave_advances_existing_ancestor_wip_and_refuses_diverged(
    sandbox: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    code_repo = sandbox.pc1["code"]

    # Crea wip/pc1/demo al commit iniziale, poi fa avanzare main.
    _git(code_repo, sandbox.env, "branch", "wip/pc1/demo", "main")
    (code_repo / "main_step.txt").write_text("avanti\n", encoding="utf-8")
    _git(code_repo, sandbox.env, "add", "-A")
    _git(code_repo, sandbox.env, "commit", "-m", "avanza main")
    main_sha = _git(code_repo, sandbox.env, "rev-parse", "main").stdout.strip()

    (code_repo / "wip_work.txt").write_text("lavoro\n", encoding="utf-8")
    assert sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--repo", "progetti/demo", "--yes") == 0
    assert _git(code_repo, sandbox.env, "rev-parse", "main").stdout.strip() == main_sha
    assert _git(code_repo, sandbox.env, "merge-base", "--is-ancestor", "main", "wip/pc1/demo").returncode == 0

    # Ora main diverge rispetto a wip/pc1/demo: leave da main deve rifiutare.
    _git(code_repo, sandbox.env, "checkout", "main")
    (code_repo / "main_diverge.txt").write_text("diverge\n", encoding="utf-8")
    _git(code_repo, sandbox.env, "add", "-A")
    _git(code_repo, sandbox.env, "commit", "-m", "diverge main")
    diverged_main_sha = _git(code_repo, sandbox.env, "rev-parse", "main").stdout.strip()

    rc = sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--yes")
    assert rc == 1
    assert "eliminalo in locale e su origin" in capsys.readouterr().err  # dopo uno squash è l'unica uscita
    assert _git(code_repo, sandbox.env, "symbolic-ref", "--short", "HEAD").stdout.strip() == "main"
    assert _git(code_repo, sandbox.env, "rev-parse", "main").stdout.strip() == diverged_main_sha


@pytest.mark.parametrize(
    "secret_path",
    [
        ".env",
        ".env.local",
        "sub/.env.production",
        "cert.pem",
        "server.key",
        "id_rsa",
        "id_ed25519",
        "id_custom",
        "bundle.p12",
    ],
)
def test_leave_refuses_secret_files(sandbox: Sandbox, secret_path: str, capsys: pytest.CaptureFixture[str]) -> None:
    code_repo = sandbox.pc1["code"]
    proj_repo = sandbox.pc1["projects"]
    full = code_repo / secret_path
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text("segreto\n", encoding="utf-8")

    rc = sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--repo", "progetti/demo", "--yes")
    assert rc == 1
    assert "segreto" in capsys.readouterr().err
    assert not (proj_repo / "demo" / "scheda.md").exists()
    assert _git(code_repo, sandbox.env, "rev-parse", "HEAD").stdout.strip() == sandbox.initial_code_sha


def test_leave_allows_env_example(sandbox: Sandbox) -> None:
    (sandbox.pc1["code"] / ".env.example").write_text("KEY=valore\n", encoding="utf-8")
    assert sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--repo", "progetti/demo", "--yes") == 0


def test_leave_refuses_operation_in_progress(sandbox: Sandbox, capsys: pytest.CaptureFixture[str]) -> None:
    code_repo = sandbox.pc1["code"]
    (code_repo / ".git" / "MERGE_HEAD").write_text(f"{sandbox.initial_code_sha}\n", encoding="utf-8")

    rc = sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--repo", "progetti/demo", "--yes")
    assert rc == 1
    assert "merge" in capsys.readouterr().err


def test_leave_rejected_push_leaves_card_unchanged(
    sandbox: Sandbox,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Prima creazione valida della scheda.
    assert sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--repo", "progetti/demo", "--yes") == 0
    card_path = sandbox.pc1["projects"] / "demo" / "scheda.md"
    card_before = card_path.read_text(encoding="utf-8")
    proj_sha_before = _git(sandbox.pc1["projects"], sandbox.env, "rev-parse", "HEAD").stdout.strip()

    # Un secondo clone manda avanti origin/wip/pc1/demo.
    pc2 = sandbox.add_machine("pc2")
    _git(pc2["code"], sandbox.env, "fetch", "origin")
    _git(pc2["code"], sandbox.env, "checkout", "-b", "wip/pc1/demo", "--track", "origin/wip/pc1/demo")
    (pc2["code"] / "remote.txt").write_text("da remoto\n", encoding="utf-8")
    _git(pc2["code"], sandbox.env, "add", "-A")
    _git(pc2["code"], sandbox.env, "commit", "-m", "commit remoto")
    _git(pc2["code"], sandbox.env, "push", "origin", "wip/pc1/demo:wip/pc1/demo")

    # pc1 prova leave senza avere il commit remoto: push rifiutato.
    (sandbox.pc1["code"] / "local.txt").write_text("locale\n", encoding="utf-8")
    rc = sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "-m", "tentativo", "--yes")
    assert rc == 1
    assert "rifiutato" in capsys.readouterr().err.lower()
    assert card_path.read_text(encoding="utf-8") == card_before
    assert _git(sandbox.pc1["projects"], sandbox.env, "rev-parse", "HEAD").stdout.strip() == proj_sha_before


def test_projects_commit_contains_only_scheda_even_with_other_staged_files(sandbox: Sandbox) -> None:
    proj_repo = sandbox.pc1["projects"]
    other = proj_repo / "other.txt"
    other.write_text("non committare\n", encoding="utf-8")
    _git(proj_repo, sandbox.env, "add", "other.txt")

    rc = sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--repo", "progetti/demo", "--yes")
    assert rc == 0

    files = _git(proj_repo, sandbox.env, "show", "--name-only", "--pretty=format:", "HEAD").stdout.splitlines()
    assert files == ["demo/scheda.md"]
    staged = _git(proj_repo, sandbox.env, "diff", "--cached", "--name-only").stdout.splitlines()
    assert staged == ["other.txt"]


def test_projects_push_failure_keeps_commit_and_reports_it(
    sandbox: Sandbox,
    capsys: pytest.CaptureFixture[str],
) -> None:
    hook = sandbox.projects_bare / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'bloccato dal test' >&2\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)

    bare_before = _git(sandbox.projects_bare, sandbox.env, "rev-parse", "main").stdout.strip()
    rc = sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--repo", "progetti/demo", "--yes")
    assert rc == 1
    err = capsys.readouterr().err.lower()
    assert "commit resta" in err

    local_after = _git(sandbox.pc1["projects"], sandbox.env, "rev-parse", "main").stdout.strip()
    bare_after = _git(sandbox.projects_bare, sandbox.env, "rev-parse", "main").stdout.strip()
    assert local_after != bare_before
    assert bare_after == bare_before


def test_take_on_second_clone_receives_same_content(sandbox: Sandbox) -> None:
    (sandbox.pc1["code"] / "feature.txt").write_text("ciao dal pc1\n", encoding="utf-8")
    assert sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--repo", "progetti/demo", "--yes") == 0

    pc2 = sandbox.add_machine("pc2")
    assert sandbox.run_cli("pc2", pc2, "take", "demo", "--yes") == 0

    assert _git(pc2["code"], sandbox.env, "symbolic-ref", "--short", "HEAD").stdout.strip() == "wip/pc1/demo"
    assert (pc2["code"] / "feature.txt").read_text(encoding="utf-8") == "ciao dal pc1\n"

    _git(sandbox.pc1["projects"], sandbox.env, "pull", "--ff-only", "origin", "main")
    card = handover.parse((sandbox.pc1["projects"] / "demo" / "scheda.md").read_text(encoding="utf-8"))
    assert card.header["holder"] == "pc2"
    assert card.header["since"] != ""
    assert card.header["updated"] != ""
    assert card.header["updated_by"] == "pc2"
    assert "preso in carico su wip/pc1/demo" in dict(card.sections)["Storia"]


def test_take_says_how_to_get_a_branch_that_is_still_on_the_server(
    sandbox: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    assert sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--repo", "progetti/demo", "--yes") == 0
    card_path = sandbox.pc1["projects"] / "demo" / "scheda.md"
    for branch, hint in (("agent/0123456789ab", True), ("wip/altro/demo", False)):
        card = handover.set_header(handover.parse(card_path.read_text(encoding="utf-8")), "branch", branch)
        card_path.write_text(handover.render(card), encoding="utf-8")
        _git(sandbox.pc1["projects"], sandbox.env, "commit", "-am", f"scheda su {branch}")
        _git(sandbox.pc1["projects"], sandbox.env, "push", "origin", "main")
        capsys.readouterr()

        assert sandbox.run_cli("pc1", sandbox.pc1, "take", "demo", "--yes") == 1

        error = capsys.readouterr().err
        assert branch in error and ("Pubblica il ramo" in error) is hint


def test_take_refuses_dirty_working_tree(sandbox: Sandbox, capsys: pytest.CaptureFixture[str]) -> None:
    assert sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--repo", "progetti/demo", "--yes") == 0

    pc2 = sandbox.add_machine("pc2")
    (pc2["code"] / "init.txt").write_text("sporco\n", encoding="utf-8")

    rc = sandbox.run_cli("pc2", pc2, "take", "demo", "--yes")
    assert rc == 1
    assert "modifiche" in capsys.readouterr().err.lower()
    assert _git(pc2["code"], sandbox.env, "symbolic-ref", "--short", "HEAD").stdout.strip() == "main"


def test_holder_other_machine_asks_confirmation(
    sandbox: Sandbox,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert sandbox.run_cli("pc1", sandbox.pc1, "leave", "demo", "--repo", "progetti/demo", "--yes") == 0
    assert sandbox.run_cli("pc1", sandbox.pc1, "take", "demo", "--yes") == 0

    pc2 = sandbox.add_machine("pc2")

    # Rifiuto su take.
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    assert sandbox.run_cli("pc2", pc2, "take", "demo") == 1
    assert "pc1" in capsys.readouterr().out

    # Rifiuto su leave.
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    assert sandbox.run_cli("pc2", pc2, "leave", "demo") == 1
    assert "pc1" in capsys.readouterr().out

    # Conferma su take.
    monkeypatch.setattr("builtins.input", lambda _prompt: "s")
    assert sandbox.run_cli("pc2", pc2, "take", "demo") == 0
    card = handover.parse((pc2["projects"] / "demo" / "scheda.md").read_text(encoding="utf-8"))
    assert card.header["holder"] == "pc2"


def test_status_lists_only_projects_with_card(sandbox: Sandbox, capsys: pytest.CaptureFixture[str]) -> None:
    proj_repo = sandbox.pc1["projects"]

    alpha = proj_repo / "alpha"
    alpha.mkdir()
    (alpha / "scheda.md").write_text(
        handover.render(
            handover.Card(
                header={
                    "repo": "progetti/alpha",
                    "branch": "wip/studio/alpha",
                    "holder": "studio",
                    "since": "2026-12-25T05:10:00+01:00",
                    "updated": "2026-12-25T05:10:00+01:00",
                    "updated_by": "studio",
                },
                preamble="# Alpha",
                sections=[(s, "") for s in handover.STANDARD_SECTIONS],
            )
        ),
        encoding="utf-8",
    )

    beta = proj_repo / "beta"
    beta.mkdir()
    (beta / "scheda.md").write_text(
        handover.render(
            handover.Card(
                header={
                    "repo": "progetti/beta",
                    "branch": "agent/t1",
                    "holder": "",
                    "since": "",
                    "updated": "2026-12-25T05:10:00+01:00",
                    "updated_by": "server",
                },
                preamble="# Beta",
                sections=[(s, "") for s in handover.STANDARD_SECTIONS],
            )
        ),
        encoding="utf-8",
    )

    assert sandbox.run_cli("pc1", sandbox.pc1, "status") == 0
    out = capsys.readouterr().out
    assert "alpha" in out
    assert "studio" in out
    assert "wip/studio/alpha" in out
    assert "beta" in out
    assert "libero" in out
    assert "agent/t1" in out
    assert "demo" not in out


@pytest.mark.parametrize("branch", ["--orphan", "-f", "a..b", "wip/x y", "refs/heads/../x"])
def test_take_refuses_a_branch_name_that_is_not_one(
    sandbox: Sandbox, capsys: pytest.CaptureFixture[str], branch: str
) -> None:
    pc = sandbox.add_machine("pc")
    assert sandbox.run_cli("pc", pc, "leave", "demo", "--repo", "progetti/demo", "--yes") == 0
    card_path = pc["projects"] / "demo" / "scheda.md"
    card_path.write_text(handover.render(handover.set_header(handover.parse(card_path.read_text()), "branch", branch)))
    _git(pc["projects"], sandbox.env, "commit", "-qam", "ramo strano")
    _git(pc["projects"], sandbox.env, "push", "-q", "origin", "HEAD")
    before = _git(pc["code"], sandbox.env, "symbolic-ref", "HEAD").stdout
    assert sandbox.run_cli("pc", pc, "take", "demo") == 1
    assert "nome non valido" in capsys.readouterr().err
    assert _git(pc["code"], sandbox.env, "symbolic-ref", "HEAD").stdout == before
