#!/usr/bin/env python3
"""Passaggio di mano dei progetti tramite git e scheda.md (solo libreria standard)."""

from __future__ import annotations

import argparse
import os
import re
import socket
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath

CARD_FILENAME = "scheda.md"
STANDARD_HEADER_KEYS: tuple[str, ...] = (
    "repo",
    "branch",
    "holder",
    "since",
    "updated",
    "updated_by",
)
STANDARD_SECTIONS: tuple[str, ...] = (
    "Obiettivo",
    "Stato",
    "Prossimi passi",
    "Decisioni",
    "Verifica",
    "Trappole",
    "Storia",
)

_NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
_SECTION_RE = re.compile(r"^## (.+)$")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_DEMOTE_HEADING_RE = re.compile(r"^#{1,2}(?=[ \t])")
_SECTION_MAX = 4000
_SECRET_EXACT: frozenset[str] = frozenset({".env", "id_rsa", "id_ed25519"})
_SECRET_SUFFIXES: tuple[str, ...] = (".pem", ".key", ".p12")


class HandoverError(Exception):
    """Operazione rifiutata o fallita (uscita 1)."""


class UsageError(Exception):
    """Argomenti o configurazione non validi (uscita 2)."""


# ---------------------------------------------------------------------------
# Funzioni pure sulla scheda (scheda.md)
# ---------------------------------------------------------------------------


@dataclass
class Card:
    """Contenuto strutturato di una scheda di progetto."""

    header: dict[str, str] = field(default_factory=dict)
    preamble: str = ""
    sections: list[tuple[str, str]] = field(default_factory=list)


def _update_fence(line: str, fence_char: str | None, fence_len: int) -> tuple[str | None, int, bool]:
    """Aggiorna lo stato del blocco di codice per una riga; ritorna (char, len, is_fence)."""
    fence_match = _FENCE_RE.match(line)
    if not fence_match:
        return fence_char, fence_len, False
    marker, rest = fence_match.group(1), fence_match.group(2)
    if fence_char is None:
        return marker[0], len(marker), True
    if marker[0] == fence_char and len(marker) >= fence_len and rest.strip() == "":
        return None, 0, True
    return fence_char, fence_len, True


def safe_text(text: str, limit: int = _SECTION_MAX) -> str:
    """Rende sicuro un testo esterno per una sezione: abbassa #/## a ###, chiude fence aperti, limita la lunghezza."""
    text = text or ""
    if len(text) > limit:
        text = text[:limit].rstrip() + "\n…"
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out_lines: list[str] = []
    fence_char: str | None = None
    fence_len = 0
    for line in lines:
        fence_char, fence_len, is_fence = _update_fence(line, fence_char, fence_len)
        if not is_fence and fence_char is None:
            line = _DEMOTE_HEADING_RE.sub("###", line)
        out_lines.append(line)
    if fence_char is not None:
        out_lines.append(fence_char * fence_len)
    while out_lines and not out_lines[0].strip():
        out_lines.pop(0)
    while out_lines and not out_lines[-1].strip():
        out_lines.pop()
    return "\n".join(out_lines)


def parse(text: str) -> Card:
    """Legge il testo di scheda.md senza dipendere da YAML."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")

    header: dict[str, str] = {}
    body_lines = lines

    if lines and lines[0] == "---":
        close_idx: int | None = None
        for idx in range(1, len(lines)):
            if lines[idx] == "---":
                close_idx = idx
                break
        if close_idx is not None:
            for line in lines[1:close_idx]:
                if ":" not in line:
                    continue
                key, value = line.split(":", 1)
                clean_key = key.strip()
                if clean_key:
                    header[clean_key] = value.strip()
            body_lines = lines[close_idx + 1 :]

    preamble_lines: list[str] = []
    sections: list[tuple[str, str]] = []
    current_title: str | None = None
    current_lines: list[str] = []
    fence_char: str | None = None
    fence_len = 0

    for line in body_lines:
        fence_char, fence_len, is_fence = _update_fence(line, fence_char, fence_len)
        if not is_fence and fence_char is None:
            sec_match = _SECTION_RE.match(line)
            if sec_match:
                if current_title is not None:
                    sections.append((current_title, "\n".join(current_lines).strip("\n")))
                current_title = sec_match.group(1).strip()
                current_lines = []
                continue

        if current_title is None:
            preamble_lines.append(line)
        else:
            current_lines.append(line)

    if current_title is not None:
        sections.append((current_title, "\n".join(current_lines).strip("\n")))

    preamble = "\n".join(preamble_lines).strip("\n")
    return Card(header=header, preamble=preamble, sections=sections)


def render(card: Card) -> str:
    """Serializza una Card in formato scheda.md."""
    header_block = ""
    if card.header:
        header_lines = ["---"]
        for key, value in card.header.items():
            clean_key = key.strip()
            if not clean_key:
                continue
            clean_val = value.strip()
            header_lines.append(f"{clean_key}: {clean_val}" if clean_val else f"{clean_key}:")
        header_lines.append("---")
        header_block = "\n".join(header_lines) + "\n"

    body_parts: list[str] = []
    preamble = card.preamble.strip("\n")
    if preamble:
        body_parts.append(preamble)

    for title, body in card.sections:
        clean_title = title.strip()
        clean_body = body.strip("\n")
        if clean_body:
            body_parts.append(f"## {clean_title}\n{clean_body}")
        else:
            body_parts.append(f"## {clean_title}")

    body_block = "\n\n".join(body_parts)
    if not header_block and not body_block:
        return ""
    if body_block:
        return header_block + body_block + "\n"
    return header_block


def new_card(title: str, repo: str = "", goal: str = "") -> Card:
    """Crea una scheda nuova con la testata e le sezioni standard."""
    header = {key: "" for key in STANDARD_HEADER_KEYS}
    header["repo"] = repo.strip()
    clean_title = title.strip() or "Progetto"
    clean_goal = goal.strip("\n")
    sections = [(section, clean_goal if section == "Obiettivo" else "") for section in STANDARD_SECTIONS]
    return Card(header=header, preamble=f"# {clean_title}", sections=sections)


def set_header(card: Card, key: str, value: str) -> Card:
    """Restituisce una copia della scheda con la chiave di testata aggiornata."""
    new_header = dict(card.header)
    new_header[key] = value.strip()
    return Card(header=new_header, preamble=card.preamble, sections=list(card.sections))


def set_section(card: Card, title: str, body: str) -> Card:
    """Sostituisce il corpo di una sezione o la aggiunge in coda."""
    clean_body = body.strip("\n")
    new_sections: list[tuple[str, str]] = []
    found = False
    for sec_title, sec_body in card.sections:
        if not found and sec_title == title:
            new_sections.append((sec_title, clean_body))
            found = True
        else:
            new_sections.append((sec_title, sec_body))
    if not found:
        new_sections.append((title, clean_body))
    return Card(header=dict(card.header), preamble=card.preamble, sections=new_sections)


def append_history(card: Card, timestamp: str, actor: str, message: str) -> Card:
    """Aggiunge una voce in fondo alla sezione Storia."""
    line = f"- {timestamp}, {actor}: {message}"
    existing = ""
    for sec_title, sec_body in card.sections:
        if sec_title == "Storia":
            existing = sec_body.strip("\n")
            break
    updated_body = f"{existing}\n{line}" if existing else line
    return set_section(card, "Storia", updated_body)


def is_secret_filename(path: str) -> bool:
    """Riconosce i nomi file da segreto da bloccare prima del commit."""
    name = PurePosixPath(path.replace("\\", "/")).name.lower()
    if not name:
        return False
    if name in _SECRET_EXACT:
        return True
    if name.startswith(".env.") and name != ".env.example":
        return True
    if name.startswith("id_"):
        return True
    return name.endswith(_SECRET_SUFFIXES)


def normalize_machine_name(raw: str) -> str:
    """Normalizza l'hostname: minuscolo e caratteri non ammessi sostituiti da '-'."""
    cleaned = re.sub(r"[^a-z0-9-]", "-", raw.strip().lower()).strip("-")
    return cleaned[:63]


def is_valid_name(value: str) -> bool:
    """Controlla la regola comune per slug e nomi di macchina."""
    return _NAME_RE.fullmatch(value) is not None


def parse_porcelain_z(output: str) -> list[tuple[str, str]]:
    """Estrae coppie (codice_stato, percorso) da `git status --porcelain=v1 -z -uall`."""
    tokens = output.split("\0")
    entries: list[tuple[str, str]] = []
    idx = 0
    while idx < len(tokens):
        token = tokens[idx]
        if len(token) < 4:
            idx += 1
            continue
        xy = token[:2]
        path = token[3:]
        entries.append((xy, path))
        if xy[0] in ("R", "C") or xy[1] in ("R", "C"):
            idx += 2
        else:
            idx += 1
    return entries


def is_new_entry(xy: str) -> bool:
    """Indica se una voce di git status aggiunge un nuovo file al repository."""
    if xy == "??":
        return True
    if xy[1] == "D":
        return False
    return xy[0] in ("A", "C", "R") or xy[1] in ("A", "C", "R")


# ---------------------------------------------------------------------------
# Funzioni git
# ---------------------------------------------------------------------------


def run_git(
    repo: Path,
    args: Sequence[str],
    *,
    check: bool = True,
    timeout: int = 30,
) -> subprocess.CompletedProcess[str]:
    """Esegue un comando git con lista di argomenti e senza prompt interattivi."""
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            check=False,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise HandoverError("git non trovato nel PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        cmd = " ".join(args)
        raise HandoverError(f"Comando git scaduto ({timeout}s): git {cmd}") from exc

    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        cmd = " ".join(args)
        raise HandoverError(f"git {cmd} fallito: {detail or f'codice {proc.returncode}'}")
    return proc


def is_git_repo_root(path: Path) -> bool:
    """Verifica che il percorso esista e sia la radice di un repository git."""
    if not path.is_dir():
        return False
    proc = run_git(path, ["rev-parse", "--show-toplevel"], check=False)
    if proc.returncode != 0:
        return False
    top = Path(proc.stdout.strip()).resolve()
    return top == path.resolve()


def git_dir(repo: Path) -> Path:
    """Restituisce la cartella .git effettiva (anche in caso di worktree)."""
    proc = run_git(repo, ["rev-parse", "--git-dir"])
    raw = Path(proc.stdout.strip())
    return raw if raw.is_absolute() else (repo / raw).resolve()


def operation_in_progress(repo: Path) -> str | None:
    """Rileva rebase, merge o altre operazioni git lasciate a metà."""
    gdir = git_dir(repo)
    checks: tuple[tuple[str, str], ...] = (
        ("rebase-merge", "rebase"),
        ("rebase-apply", "rebase"),
        ("MERGE_HEAD", "merge"),
        ("CHERRY_PICK_HEAD", "cherry-pick"),
        ("REVERT_HEAD", "revert"),
        ("BISECT_LOG", "bisect"),
    )
    for marker, label in checks:
        if (gdir / marker).exists():
            return label
    return None


def status_entries(repo: Path) -> list[tuple[str, str]]:
    """Legge lo stato della copia di lavoro includendo tutti i file non tracciati."""
    proc = run_git(repo, ["status", "--porcelain=v1", "-z", "-uall"])
    return parse_porcelain_z(proc.stdout)


def current_branch(repo: Path) -> str | None:
    """Restituisce il nome del ramo corrente, o None in detached HEAD."""
    proc = run_git(repo, ["symbolic-ref", "--short", "-q", "HEAD"], check=False)
    if proc.returncode != 0:
        return None
    name = proc.stdout.strip()
    return name or None


def has_commits(repo: Path) -> bool:
    """Indica se HEAD punta a un commit esistente."""
    return run_git(repo, ["rev-parse", "--verify", "-q", "HEAD"], check=False).returncode == 0


def ref_exists(repo: Path, ref: str) -> bool:
    """Controlla se una ref git esiste."""
    return run_git(repo, ["show-ref", "--verify", "--quiet", ref], check=False).returncode == 0


def check_branch_name(repo: Path, branch: str) -> None:
    """Il ramo viene da un file che altri scrivono: deve essere un nome di ramo, non un'opzione di git."""
    if branch.startswith("-") or run_git(repo, ["check-ref-format", f"refs/heads/{branch}"], check=False).returncode != 0:
        raise HandoverError(f"La scheda indica un ramo dal nome non valido: '{branch}'.")


def is_ancestor(repo: Path, ancestor: str, descendant: str) -> bool:
    """Controlla se ancestor è antenato (o uguale) di descendant."""
    proc = run_git(repo, ["merge-base", "--is-ancestor", ancestor, descendant], check=False)
    if proc.returncode == 0:
        return True
    if proc.returncode == 1:
        return False
    detail = (proc.stderr or proc.stdout).strip()
    raise HandoverError(f"Impossibile verificare gli antenati tra {ancestor} e {descendant}: {detail}")


def main_branches(repo: Path) -> set[str]:
    """Insieme dei rami principali su cui non si deve mai fare commit."""
    names = {"main", "master"}
    proc = run_git(repo, ["symbolic-ref", "--short", "refs/remotes/origin/HEAD"], check=False)
    if proc.returncode == 0:
        ref = proc.stdout.strip()
        if ref.startswith("origin/"):
            ref = ref[len("origin/") :]
        if ref:
            names.add(ref)
    return names


def short_sha(repo: Path, ref: str = "HEAD") -> str:
    """Restituisce lo SHA breve di una ref."""
    return run_git(repo, ["rev-parse", "--short", ref]).stdout.strip()


def pull_projects(projects_repo: Path, branch: str) -> None:
    """Aggiorna il repository dei progetti in solo fast-forward."""
    proc = run_git(projects_repo, ["pull", "--ff-only", "origin", branch], check=False, timeout=20)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise HandoverError(
            f"Impossibile aggiornare il repository dei progetti ({branch}): "
            f"{detail or f'codice {proc.returncode}'}"
        )


def commit_and_push_card(
    projects_repo: Path,
    branch: str,
    rel_card: str,
    commit_message: str,
) -> tuple[bool, bool, str]:
    """Fa il commit del solo scheda.md e prova il push. Ritorna (committed, pushed, error)."""
    run_git(projects_repo, ["add", "--", rel_card])
    diff_proc = run_git(projects_repo, ["diff", "--cached", "--quiet", "--", rel_card], check=False)
    if diff_proc.returncode == 0:
        return (False, True, "")
    if diff_proc.returncode != 1:
        detail = (diff_proc.stderr or diff_proc.stdout).strip()
        raise HandoverError(f"Impossibile verificare le modifiche alla scheda: {detail}")

    run_git(projects_repo, ["commit", "-m", commit_message, "--", rel_card])
    push_proc = run_git(projects_repo, ["push", "origin", branch], check=False, timeout=30)
    if push_proc.returncode != 0:
        detail = (push_proc.stderr or push_proc.stdout).strip()
        return (True, False, detail or f"codice {push_proc.returncode}")
    return (True, True, "")


# ---------------------------------------------------------------------------
# Configurazione, validazione e interazione
# ---------------------------------------------------------------------------


def resolve_workspace(raw: str | None) -> Path:
    """Determina e controlla la cartella radice del workspace."""
    value = raw if raw is not None else os.environ.get("HANDOVER_WORKSPACE")
    if not value:
        raise UsageError("Specifica la radice del workspace con --workspace o HANDOVER_WORKSPACE.")
    path = Path(value).expanduser().resolve()
    if not path.is_dir():
        raise UsageError(f"La cartella del workspace non esiste: {path}")
    return path


def resolve_projects_repo(raw: str | None, workspace: Path) -> Path:
    """Determina e controlla il repository dei progetti."""
    value = raw if raw is not None else os.environ.get("HANDOVER_PROJECTS_REPO")
    if not value:
        raise UsageError(
            "Specifica il repository dei progetti con --projects-repo o HANDOVER_PROJECTS_REPO."
        )
    candidate = Path(value).expanduser()
    path = candidate.resolve() if candidate.is_absolute() else (workspace / candidate).resolve()
    if not is_git_repo_root(path):
        raise HandoverError(f"Il repository dei progetti non è una radice git valida: {path}")
    return path


def resolve_machine(raw: str | None) -> str:
    """Determina e valida il nome della macchina."""
    explicit = raw if raw is not None else os.environ.get("HANDOVER_MACHINE")
    if explicit is not None:
        if not is_valid_name(explicit):
            raise UsageError(
                f"Nome macchina non valido: '{explicit}' (ammessi a-z, 0-9 e '-', 1-63 caratteri)."
            )
        return explicit
    machine = normalize_machine_name(socket.gethostname())
    if not is_valid_name(machine):
        raise UsageError(
            f"Impossibile ricavare un nome macchina valido dall'hostname: '{socket.gethostname()}'."
        )
    return machine


def validate_slug(slug: str) -> str:
    """Valida lo slug di un progetto."""
    if not is_valid_name(slug):
        raise UsageError(f"Slug non valido: '{slug}' (ammessi a-z, 0-9 e '-', 1-63 caratteri).")
    return slug


def normalize_repo_rel(raw: str, workspace: Path) -> str:
    """Valida che il percorso del repository di codice sia relativo al workspace."""
    cleaned = raw.strip().replace("\\", "/")
    if not cleaned:
        raise HandoverError("Percorso del repository di codice vuoto.")
    if cleaned.startswith("/") or Path(cleaned).is_absolute():
        raise HandoverError(f"Il percorso 'repo' deve essere relativo al workspace: {raw}")
    target = (workspace / cleaned).resolve()
    if not target.is_relative_to(workspace.resolve()):
        raise HandoverError(f"Il percorso 'repo' esce dal workspace: {raw}")
    rel = target.relative_to(workspace.resolve()).as_posix()
    if not rel or rel == ".":
        raise HandoverError(f"Il percorso 'repo' non può indicare la radice del workspace: {raw}")
    return rel


def resolve_code_repo(repo_rel: str, workspace: Path) -> tuple[str, Path]:
    """Risolve e verifica il repository di codice collegato a un progetto."""
    normalized = normalize_repo_rel(repo_rel, workspace)
    code_repo = (workspace / normalized).resolve()
    if not is_git_repo_root(code_repo):
        raise HandoverError(f"Il repository di codice non è una radice git valida: {code_repo}")
    return normalized, code_repo


def locate_project_dir(projects_repo: Path, slug: str) -> Path:
    """Trova e verifica la cartella di un progetto nel repository dei progetti."""
    project_dir = projects_repo / slug
    if project_dir.is_symlink() or not project_dir.is_dir():
        raise HandoverError(f"Progetto '{slug}' non trovato in {projects_repo}.")
    resolved = project_dir.resolve()
    if not resolved.is_relative_to(projects_repo.resolve()):
        raise HandoverError(f"La cartella del progetto '{slug}' esce dal repository dei progetti.")
    return project_dir


def _read_regular_text(path: Path) -> str:
    """Legge un file regolare non-symlink; file mancanti, link o errori valgono come vuoti."""
    if path.is_symlink() or not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _without_title(text: str) -> str:
    """Restituisce il testo senza l'eventuale titolo di primo livello iniziale."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff").strip().split("\n")
    if lines and (lines[0].startswith("# ") or lines[0] == "#"):
        lines = lines[1:]
    return "\n".join(lines).strip()


def extract_readme_title(readme_path: Path, fallback: str) -> str:
    """Legge la prima riga '# ' di README.md oppure usa lo slug."""
    content = _read_regular_text(readme_path)
    for line in content.splitlines():
        if line.startswith("# "):
            title = line[2:].strip()
            if title:
                return title
    return fallback


def extract_project_goal(project_dir: Path) -> str:
    """Ricava l'obiettivo da brief.md senza il titolo, o da README.md se resta vuoto."""
    for filename in ("brief.md", "README.md"):
        raw = _read_regular_text(project_dir / filename)
        goal = safe_text(_without_title(raw))
        if goal:
            return goal
    return ""


def read_card_if_exists(card_path: Path) -> Card | None:
    """Legge e analizza scheda.md se esiste come file regolare."""
    if card_path.is_symlink():
        raise HandoverError(f"La scheda non può essere un link simbolico: {card_path}")
    if not card_path.is_file():
        return None
    try:
        text = card_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise HandoverError(f"Impossibile leggere {card_path}: {exc}") from exc
    return parse(text)


def ask_confirm(prompt: str, input_fn: Callable[[str], str] | None = None) -> bool:
    """Chiede una conferma sì/no all'utente."""
    reader = input if input_fn is None else input_fn
    try:
        answer = reader(f"{prompt} [s/N] ")
    except (EOFError, KeyboardInterrupt):
        return False
    return answer.strip().lower() in {"s", "si", "sì", "y", "yes"}


def format_timestamps() -> tuple[str, str]:
    """Restituisce (iso_con_fuso, data_ora_storia)."""
    now = datetime.now().astimezone()
    return now.isoformat(timespec="seconds"), now.strftime("%Y-%m-%d %H:%M")


def require_projects_branch(projects_repo: Path) -> str:
    """Verifica che il repository dei progetti non sia in detached HEAD."""
    op = operation_in_progress(projects_repo)
    if op is not None:
        raise HandoverError(
            f"Operazione git in corso ({op}) nel repository dei progetti: "
            "completala o annullala prima di proseguire."
        )
    branch = current_branch(projects_repo)
    if branch is None:
        raise HandoverError("Il repository dei progetti è in detached HEAD.")
    return branch


# ---------------------------------------------------------------------------
# Comandi CLI
# ---------------------------------------------------------------------------


def cmd_status(args: argparse.Namespace) -> int:
    """Mostra una tabella dei progetti con una scheda."""
    workspace = resolve_workspace(getattr(args, "workspace", None))
    projects_repo = resolve_projects_repo(getattr(args, "projects_repo", None), workspace)

    try:
        pull_projects(projects_repo, require_projects_branch(projects_repo))
    except HandoverError as exc:
        print(f"Attenzione: elenco della copia locale. {exc}", file=sys.stderr)

    rows: list[tuple[str, str, str, str]] = []
    for entry in sorted(projects_repo.iterdir(), key=lambda p: p.name):
        if entry.name.startswith(".") or entry.is_symlink() or not entry.is_dir():
            continue
        card = read_card_if_exists(entry / CARD_FILENAME)
        if card is None:
            continue
        holder = card.header.get("holder", "").strip() or "libero"
        since = card.header.get("since", "").strip() or "-"
        branch = card.header.get("branch", "").strip() or "-"
        rows.append((entry.name, holder, since, branch))

    if not rows:
        print("Nessun progetto con scheda.")
        return 0

    headers = ("Slug", "Chi", "Da quando", "Ramo")
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))

    def fmt(row: tuple[str, str, str, str]) -> str:
        return "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip()

    print(fmt(headers))
    print(fmt(tuple("-" * w for w in widths)))  # type: ignore[arg-type]
    for row in rows:
        print(fmt(row))
    return 0


def cmd_leave(args: argparse.Namespace) -> int:
    """Salva e pubblica il lavoro su wip/<macchina>/<slug>, poi aggiorna la scheda."""
    workspace = resolve_workspace(getattr(args, "workspace", None))
    projects_repo = resolve_projects_repo(getattr(args, "projects_repo", None), workspace)
    machine = resolve_machine(getattr(args, "machine", None))
    slug = validate_slug(args.slug)

    proj_branch = require_projects_branch(projects_repo)
    pull_projects(projects_repo, proj_branch)  # prima di cercarlo: il progetto può essere nato altrove
    project_dir = locate_project_dir(projects_repo, slug)
    rel_card = f"{slug}/{CARD_FILENAME}"
    card_path = project_dir / CARD_FILENAME
    existing_card = read_card_if_exists(card_path)

    if args.repo is not None:
        raw_repo = args.repo
    elif existing_card is not None:
        raw_repo = existing_card.header.get("repo", "").strip()
    else:
        raw_repo = ""

    if not raw_repo:
        raise HandoverError(
            "La scheda non indica il repository di codice (chiave 'repo'); specifica --repo."
        )

    repo_rel, code_repo = resolve_code_repo(raw_repo, workspace)

    op = operation_in_progress(code_repo)
    if op is not None:
        raise HandoverError(
            f"Operazione git in corso ({op}) nel repository {code_repo}: "
            "completala o annullala prima di lasciare il lavoro."
        )

    if not has_commits(code_repo):
        raise HandoverError(f"Il repository di codice non ha ancora commit: {code_repo}")

    entries = status_entries(code_repo)
    secret_files = [path for xy, path in entries if is_new_entry(xy) and is_secret_filename(path)]
    if secret_files:
        listed = ", ".join(secret_files)
        raise HandoverError(
            f"Trovati file nuovi dal nome segreto ({listed}). "
            "Aggiungili a .gitignore o rimuovili prima di usare leave."
        )

    if existing_card is not None:
        holder = existing_card.header.get("holder", "").strip()
        if holder and holder != machine:
            print(f"Attenzione: il lavoro risulta in mano a '{holder}'.")
            if not args.yes and not ask_confirm("Vuoi continuare comunque?"):
                raise HandoverError("Operazione annullata dall'utente.")

    target_branch = f"wip/{machine}/{slug}"
    protected = main_branches(code_repo)
    if target_branch in protected:
        raise HandoverError(f"Rifiuto di usare il ramo principale '{target_branch}'.")

    if entries:
        print("File cambiati:")
        for xy, path in entries:
            print(f"  {xy} {path}")
    else:
        print("Nessuna modifica nella copia di lavoro.")

    if not args.yes and not ask_confirm(f"Confermi lasciare '{slug}' su '{target_branch}'?"):
        raise HandoverError("Operazione annullata dall'utente.")

    curr = current_branch(code_repo)
    if curr != target_branch:
        local_ref = f"refs/heads/{target_branch}"
        if not ref_exists(code_repo, local_ref):
            run_git(code_repo, ["checkout", "-b", target_branch])
        else:
            if not is_ancestor(code_repo, local_ref, "HEAD"):
                raise HandoverError(
                    f"Il ramo '{target_branch}' esiste già e non è un antenato di HEAD "
                    f"({curr or 'detached HEAD'}). Uniscilo; se il suo lavoro è già unito (per esempio con uno "
                    "squash), eliminalo in locale e su origin. Poi ripeti leave."
                )
            head_sha = run_git(code_repo, ["rev-parse", "HEAD"]).stdout.strip()
            target_sha = run_git(code_repo, ["rev-parse", local_ref]).stdout.strip()
            if target_sha != head_sha:
                run_git(code_repo, ["branch", "-f", target_branch, "HEAD"])
            run_git(code_repo, ["checkout", target_branch])

    active_branch = current_branch(code_repo)
    if active_branch is None or active_branch in protected:
        raise HandoverError(
            f"Rifiuto di fare commit sul ramo '{active_branch or 'detached HEAD'}'."
        )

    committed_code = False
    if entries:
        run_git(code_repo, ["add", "-A"])
        diff_proc = run_git(code_repo, ["diff", "--cached", "--quiet"], check=False)
        if diff_proc.returncode == 1:
            commit_msg = args.message if args.message else f"wip: {slug}"
            run_git(code_repo, ["commit", "-m", commit_msg])
            committed_code = True
        elif diff_proc.returncode != 0:
            detail = (diff_proc.stderr or diff_proc.stdout).strip()
            raise HandoverError(f"Impossibile verificare l'indice git: {detail}")

    sha_short = short_sha(code_repo, "HEAD")

    push_proc = run_git(
        code_repo,
        ["push", "origin", f"{active_branch}:{active_branch}"],
        check=False,
        timeout=60,
    )
    if push_proc.returncode != 0:
        detail = (push_proc.stderr or push_proc.stdout).strip()
        commit_note = f" (commit locale {sha_short} conservato)" if committed_code else ""
        raise HandoverError(
            f"Push rifiutato su origin/{active_branch}{commit_note}: "
            f"{detail or f'codice {push_proc.returncode}'}. "
            "Il ramo remoto potrebbe essere andato avanti; la scheda non è stata modificata."
        )

    # Aggiorna la scheda solo dopo il push riuscito del codice.
    try:
        pull_projects(projects_repo, proj_branch)
    except HandoverError as exc:
        raise HandoverError(
            f"Il ramo '{active_branch}' è stato pubblicato, ma la scheda non è stata aggiornata: {exc}"
        ) from exc

    card = read_card_if_exists(card_path)
    if card is None:
        title = extract_readme_title(project_dir / "README.md", fallback=slug)
        goal = extract_project_goal(project_dir)
        card = new_card(title, repo=repo_rel, goal=goal)
    elif args.repo is not None or not card.header.get("repo", "").strip():
        card = set_header(card, "repo", repo_rel)

    now_iso, now_hist = format_timestamps()
    card = set_header(card, "branch", active_branch)
    card = set_header(card, "holder", "")
    card = set_header(card, "since", "")
    card = set_header(card, "updated", now_iso)
    card = set_header(card, "updated_by", machine)

    if args.message:
        card = set_section(card, "Stato", args.message)
    if args.next_steps:
        card = set_section(card, "Prossimi passi", args.next_steps)

    if committed_code:
        note = f": {args.message}." if args.message else "."
        history_msg = f"lasciato su {active_branch} ({sha_short}){note}"
    else:
        history_msg = f"lasciato su {active_branch} ({sha_short}, nessuna nuova modifica)."
    card = append_history(card, now_hist, machine, history_msg)

    card_path.write_text(render(card), encoding="utf-8")

    committed_card, pushed_card, push_error = commit_and_push_card(
        projects_repo,
        proj_branch,
        rel_card,
        f"project {slug}: leave ({machine})",
    )
    if committed_card and not pushed_card:
        raise HandoverError(
            f"Ramo '{active_branch}' pubblicato e scheda committata in locale, "
            f"ma push del repository dei progetti fallito (il commit resta): {push_error}"
        )

    print(f"Lasciato '{slug}' su {active_branch} ({sha_short}).")
    return 0


def cmd_take(args: argparse.Namespace) -> int:
    """Porta il repository di codice sul ramo della scheda e segna holder."""
    workspace = resolve_workspace(getattr(args, "workspace", None))
    projects_repo = resolve_projects_repo(getattr(args, "projects_repo", None), workspace)
    machine = resolve_machine(getattr(args, "machine", None))
    slug = validate_slug(args.slug)

    proj_branch = require_projects_branch(projects_repo)
    pull_projects(projects_repo, proj_branch)  # prima di cercarlo: il progetto può essere nato altrove
    project_dir = locate_project_dir(projects_repo, slug)
    rel_card = f"{slug}/{CARD_FILENAME}"
    card_path = project_dir / CARD_FILENAME
    card = read_card_if_exists(card_path)
    if card is None:
        raise HandoverError(f"Scheda non trovata per il progetto '{slug}'.")

    raw_repo = card.header.get("repo", "").strip()
    if not raw_repo:
        raise HandoverError("La scheda non indica il repository di codice (chiave 'repo').")
    branch = card.header.get("branch", "").strip()
    if not branch:
        raise HandoverError("La scheda non indica il ramo su cui continuare (chiave 'branch').")

    _, code_repo = resolve_code_repo(raw_repo, workspace)
    check_branch_name(code_repo, branch)

    holder = card.header.get("holder", "").strip()
    if holder and holder != machine:
        print(f"Attenzione: il lavoro risulta in mano a '{holder}'.")
        if not args.yes and not ask_confirm("Vuoi prenderlo comunque?"):
            raise HandoverError("Operazione annullata dall'utente.")

    op = operation_in_progress(code_repo)
    if op is not None:
        raise HandoverError(
            f"Operazione git in corso ({op}) nel repository {code_repo}: "
            "completala o annullala prima di prendere il lavoro."
        )

    if status_entries(code_repo):
        raise HandoverError(
            f"La copia di lavoro di {code_repo} ha modifiche non salvate. "
            "Puliscila o salvale prima di usare take."
        )

    run_git(code_repo, ["fetch", "origin"], timeout=60)

    local_ref = f"refs/heads/{branch}"
    remote_ref = f"refs/remotes/origin/{branch}"
    local_exists = ref_exists(code_repo, local_ref)
    remote_exists = ref_exists(code_repo, remote_ref)

    if not local_exists:
        if not remote_exists:
            msg = f"Il ramo '{branch}' non esiste né in locale né su origin."
            if branch.startswith("agent/"):
                msg += (
                    " Il lavoro è rimasto sul server: pubblicalo dalla pagina del progetto "
                    "con «Pubblica il ramo», poi ripeti take."
                )
            raise HandoverError(msg)
        run_git(code_repo, ["checkout", "-b", branch, "--track", f"origin/{branch}"])
    else:
        if current_branch(code_repo) != branch:
            run_git(code_repo, ["checkout", branch])
        if remote_exists:
            ff_proc = run_git(code_repo, ["merge", "--ff-only", f"origin/{branch}"], check=False)
            if ff_proc.returncode != 0:
                detail = (ff_proc.stderr or ff_proc.stdout).strip()
                raise HandoverError(
                    f"Il ramo locale '{branch}' non può avanzare in fast-forward "
                    f"rispetto a origin/{branch}: {detail or f'codice {ff_proc.returncode}'}"
                )

    now_iso, now_hist = format_timestamps()
    updated_card = set_header(card, "holder", machine)
    updated_card = set_header(updated_card, "since", now_iso)
    updated_card = set_header(updated_card, "updated", now_iso)
    updated_card = set_header(updated_card, "updated_by", machine)
    updated_card = append_history(updated_card, now_hist, machine, f"preso in carico su {branch}.")

    card_path.write_text(render(updated_card), encoding="utf-8")

    committed_card, pushed_card, push_error = commit_and_push_card(
        projects_repo,
        proj_branch,
        rel_card,
        f"project {slug}: take ({machine})",
    )
    if committed_card and not pushed_card:
        raise HandoverError(
            f"Checkout portato su '{branch}' e scheda committata in locale, "
            f"ma push del repository dei progetti fallito (il commit resta): {push_error}"
        )

    print(f"Preso '{slug}' su {branch} (holder: {machine}).")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Costruisce il parser degli argomenti."""
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument(
        "--workspace",
        default=argparse.SUPPRESS,
        help="Radice del workspace (o HANDOVER_WORKSPACE).",
    )
    shared.add_argument(
        "--projects-repo",
        default=argparse.SUPPRESS,
        help="Repository dei progetti, assoluto o relativo al workspace (o HANDOVER_PROJECTS_REPO).",
    )
    shared.add_argument(
        "--machine",
        default=argparse.SUPPRESS,
        help="Nome della macchina (o HANDOVER_MACHINE, altrimenti hostname).",
    )

    parser = argparse.ArgumentParser(
        prog="handover.py",
        description="Passa i progetti tra PC e server tramite git e scheda.md.",
        parents=[shared],
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_status = subparsers.add_parser(
        "status",
        help="Elenca i progetti con una scheda.",
        parents=[shared],
    )
    p_status.set_defaults(func=cmd_status)

    p_leave = subparsers.add_parser(
        "leave",
        help="Pubblica il lavoro corrente su wip/<macchina>/<slug> e aggiorna la scheda.",
        parents=[shared],
    )
    p_leave.add_argument("slug", help="Slug del progetto.")
    p_leave.add_argument("-m", "--message", help="Messaggio di commit (e nota di Stato).")
    p_leave.add_argument("--next", dest="next_steps", help="Aggiorna la sezione 'Prossimi passi'.")
    p_leave.add_argument("--repo", help="Percorso del repository di codice relativo al workspace.")
    p_leave.add_argument("-y", "--yes", action="store_true", help="Non chiedere conferma.")
    p_leave.set_defaults(func=cmd_leave)

    p_take = subparsers.add_parser(
        "take",
        help="Porta il repository sul ramo della scheda e segna questa macchina come holder.",
        parents=[shared],
    )
    p_take.add_argument("slug", help="Slug del progetto.")
    p_take.add_argument("-y", "--yes", action="store_true", help="Non chiedere conferma.")
    p_take.set_defaults(func=cmd_take)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Punto di ingresso da riga di comando."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else 2

    try:
        return int(args.func(args))
    except UsageError as exc:
        print(f"Errore: {exc}", file=sys.stderr)
        return 2
    except HandoverError as exc:
        print(f"Errore: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
