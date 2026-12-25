"""The protected area where a job runs commands (docs/tasks/T7_4_CONTRACT.md): bubblewrap without privileges, a system call
filter, and a systemd scope with a cap on memory and processes. Nothing of the machine is in it but what `Area` lists, and
there is no network: the ways out are the sockets of `gateway`, reached through `relay`.

The code that runs inside is treated as hostile, and so is what it leaves in the worktree: the runner reads it only
through another area (`harvest`).
"""
from __future__ import annotations

import functools
import os
import shutil
import stat
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import seccomp
from .gateway import MODEL_SOCKET, PACKAGES_SOCKET
from .sandbox_config import SandboxConfig

HOME = "/home/agent"
RUN = "/run/job"
PYTHON = "/usr/bin/python3"
MODEL_PORT, PACKAGES_PORT = 8080, 3128
MODEL_URL = f"http://127.0.0.1:{MODEL_PORT}/v1"
PATH = "/usr/local/bin:/usr/bin:/bin"
# What programs need of /etc: certificates, the linker, the alternatives. No users, hosts or settings of the machine
ETC = ("/etc/ssl/certs", "/etc/ssl/openssl.cnf", "/etc/ca-certificates", "/etc/pki/tls/certs", "/etc/pki/ca-trust",
       "/etc/alternatives", "/etc/ld.so.cache", "/etc/ld.so.conf", "/etc/ld.so.conf.d", "/etc/localtime", "/etc/mime.types")
# What git needs of a repository's `.git` to read it. No configuration, hooks, submodules or other worktrees
GIT_PARTS = ("HEAD", "objects", "refs", "packed-refs", "reftable", "shallow", "info")
PROGRAMS = {name: Path(__file__).with_name(name) for name in ("relay.py", "collect.py")}

# Before bubblewrap, in the scope. The process moves one group below the one with the caps: the files of its own group
# belong to the user, and a program could write there. The caps must be real: a machine may not delegate them.
# SIGINT reaches the whole process group: here it is ignored, or bubblewrap would die and take everybody with it before
# the command could save. SIGTERM ends it. bubblewrap stays in the area as process 1, with its environment: an empty one
LAUNCH = """
group=/sys/fs/cgroup$(sed -n s/^0:://p /proc/self/cgroup)
if [ "$(cat "$group/memory.max" 2>/dev/null)" != "$1" ] || ! mkdir "$group/in" || ! echo $$ > "$group/in/cgroup.procs"; then
    echo "Error: il tetto di memoria dell'area protetta non funziona su questa macchina" >&2; exit 125
fi
trap '' INT
exec 9< "$2"; shift 2
exec env -i "$@"
"""


class SandboxError(RuntimeError):
    pass


def check() -> str | None:
    """Why the area cannot work on this machine, or None. It really opens one: a kernel or a container may forbid it."""
    if not Path(PYTHON).exists():
        return f"manca {PYTHON}"
    for program in ("bwrap", "systemd-run"):
        if shutil.which(program) is None:
            return f"manca il comando {program}"
    code = seccomp.program()
    if code is None:
        return "architettura non prevista dal filtro delle chiamate di sistema"
    with tempfile.NamedTemporaryFile() as filter_file:
        filter_file.write(code)
        filter_file.flush()
        argv = [*_launch(SandboxConfig(), None, Path(filter_file.name)), *_system(), "--", "/usr/bin/true"]
        done = subprocess.run(argv, capture_output=True, text=True, timeout=30, check=False)
    return None if done.returncode == 0 else (done.stderr.strip() or f"uscita {done.returncode}")[-300:]


@functools.cache
def _literal() -> list[str]:
    """Newer versions of systemd-run replace `$` in the arguments, the older ones do not know the option that stops it."""
    option = "--expand-environment=no"
    known = subprocess.run(["systemd-run", option, "--version"], capture_output=True, check=False).returncode == 0
    return [option] if known else []


def scope(config: SandboxConfig, unit: str | None) -> list[str]:
    """A cap on memory and processes. The command keeps its process group: whoever starts it can stop it as before."""
    return ["systemd-run", "--user", "--scope", "--quiet", "--collect", *_literal(), *(["--unit", unit] if unit else []),
            "-p", f"MemoryMax={config.memory_mib}M", "-p", "MemorySwapMax=0", "-p", f"TasksMax={config.max_processes}",
            "-p", "KillSignal=SIGKILL", "--"]


def stop_scope(unit: str) -> None:
    """Come back when no process of the scope is left. bubblewrap ends them all when it ends, but a moment later: what
    follows must not find somebody still writing."""
    subprocess.run(["systemctl", "--user", "stop", unit], capture_output=True, timeout=30, check=False)  # gone: not an error


def _launch(config: SandboxConfig, unit: str | None, filter_file: Path) -> list[str]:
    return [*scope(config, unit), "/usr/bin/bash", "-c", LAUNCH, "area", str(config.memory_mib * 2**20), str(filter_file),
            shutil.which("bwrap") or "bwrap", "--seccomp", "9"]


def _system() -> list[str]:
    args = ["--unshare-all", "--die-with-parent", "--hostname", "agent", "--ro-bind", "/usr", "/usr"]
    for name in ("bin", "sbin", "lib", "lib32", "lib64"):
        path = Path("/", name)
        if path.is_symlink():
            args += ["--symlink", os.readlink(path), str(path)]
        elif path.is_dir():
            args += ["--ro-bind", str(path), str(path)]
    for path in ETC:
        args += ["--ro-bind-try", path, path]
    return args + ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--tmpfs", "/home", "--tmpfs", "/run"]


@dataclass
class Area:
    """What the commands of one job see. `folder` is the runner's: `home` (writable) and `run` (sockets, read only)."""

    config: SandboxConfig
    folder: Path
    worktree: Path
    git_file: str  # the `.git` of the worktree as the runner made it
    cache: Path | None = None  # kept between the jobs of a repository; None: thrown away with the job
    programs: tuple[Path, ...] = ()  # folders of programs, read only: they go in the PATH too
    read_only: tuple[Path, ...] = ()
    env: dict[str, str] = field(default_factory=dict)

    @property
    def home(self) -> Path:
        return self.folder / "home"

    @property
    def run(self) -> Path:
        return self.folder / "run"

    def prepare(self) -> None:
        for path in (self.home / ".cache", self.run):
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.cache:
            self.cache.mkdir(parents=True, exist_ok=True, mode=0o700)
        for name, source in PROGRAMS.items():
            shutil.copyfile(source, self.run / name)
        code = seccomp.program()
        if code is None:
            raise SandboxError("architettura non prevista dal filtro delle chiamate di sistema")
        (self.run / "seccomp").write_bytes(code)
        ids = f"{os.getuid()}:{os.getgid()}"
        for name, text in {
            "gitconfig": repository_format(repository_of(self.git_file)), "passwd": f"agent:x:{ids}::{HOME}:/bin/bash\n",
            "group": f"agent:x:{os.getgid()}:\n", "hosts": "127.0.0.1 localhost agent\n",
        }.items():
            (self.run / name).write_text(text, encoding="utf-8")

    def path(self) -> str:
        """The PATH: the folders of programs (each one, or its `bin`), then those of the system."""
        return ":".join([*(str(path / "bin" if (path / "bin").is_dir() else path) for path in self.programs), PATH])

    def argv(self, command: list[str], unit: str | None = None) -> list[str]:
        """The command as it starts outside. It keeps stdin, stdout, stderr and the exit code."""
        check_git_file(self.worktree, self.git_file)
        args = [*_launch(self.config, unit, self.run / "seccomp"), *_system()]
        for name in ("passwd", "group", "hosts"):
            args += ["--ro-bind", str(self.run / name), f"/etc/{name}"]
        args += ["--ro-bind", str(self.run), RUN, "--bind", str(self.home), HOME]
        if self.cache:
            args += ["--bind", str(self.cache), f"{HOME}/.cache"]
        for path in (*self.programs, *self.read_only):
            args += ["--ro-bind", str(path), str(path)]
        repository, admin = repository_of(self.git_file), admin_of(self.git_file)
        for path in (*(repository / name for name in GIT_PARTS), admin):
            args += ["--ro-bind-try", str(path), str(path)]
        args += ["--ro-bind", str(self.run / "gitconfig"), str(repository / "config")]
        # Last, so nothing covers it. Its `.git` is a mount of its own: it cannot be written, moved or replaced
        args += ["--bind", str(self.worktree), str(self.worktree),
                 "--ro-bind", str(self.worktree / ".git"), str(self.worktree / ".git"), "--chdir", str(self.worktree)]
        routes = []
        # Without a .gitignore the bytecode would end in the commit
        env = {"PATH": self.path(), "HOME": HOME, "USER": "agent", "LANG": "C.UTF-8", "TERM": "dumb", "CI": "1",
               "PYTHONDONTWRITEBYTECODE": "1", "GIT_OPTIONAL_LOCKS": "0", **self.env}
        if (self.run / MODEL_SOCKET).exists():
            routes.append(f"{MODEL_PORT}={RUN}/{MODEL_SOCKET}")
        if (self.run / PACKAGES_SOCKET).exists():
            routes.append(f"{PACKAGES_PORT}={RUN}/{PACKAGES_SOCKET}")
            for name in ("HTTPS_PROXY", "HTTP_PROXY"):
                env[name] = env[name.lower()] = f"http://127.0.0.1:{PACKAGES_PORT}"
            env["NO_PROXY"] = env["no_proxy"] = "127.0.0.1,localhost"
        for name, value in env.items():
            args += ["--setenv", name, value]
        return [*args, "--", PYTHON, f"{RUN}/relay.py", *routes, "--", *command]


# ── the worktree and its repository ───────────────────────────────────────────

def read_git_file(worktree: Path) -> str:
    """The `.git` of a new worktree, read before anybody else can write there."""
    return (worktree / ".git").read_text(encoding="utf-8")


def check_git_file(worktree: Path, expected: str) -> None:
    """In the area nobody can touch it; a CLI that runs outside could."""
    path = worktree / ".git"
    try:
        same = stat.S_ISREG(path.lstat().st_mode) and path.read_text(encoding="utf-8") == expected
    except (OSError, UnicodeDecodeError):
        same = False
    if not same:
        raise SandboxError("il file .git della copia di lavoro è stato cambiato")


def admin_of(git_file: str) -> Path:
    """The folder of the worktree inside the repository's `.git`."""
    return Path(git_file.removeprefix("gitdir:").strip())


def repository_of(git_file: str) -> Path:
    return admin_of(git_file).parents[1]


def repository_format(repository: Path) -> str:
    """The configuration of a repository without what is private or runs commands: only how its files are written."""
    done = subprocess.run(["git", "config", "--file", str(repository / "config"), "--list", "-z"],
                          capture_output=True, text=True, check=False)
    lines = ["[core]", "\tbare = false"]
    for entry in done.stdout.split("\0"):
        key, _, value = entry.partition("\n")
        if key in ("core.repositoryformatversion", "extensions.objectformat", "extensions.refstorage") and value.isalnum():
            section, _, name = key.partition(".")
            lines += [f"[{section}]", f"\t{name} = {value}"]
    return "\n".join(lines) + "\n"


def remove_tree(path: Path) -> None:
    """Remove a tree a job has filled: closed folders, very deep ones, strange names. It never follows a link."""
    if not os.path.lexists(path):
        return
    if path.is_dir() and not path.is_symlink():
        subprocess.run(["find", str(path), "-type", "d", "!", "-perm", "-700", "-exec", "chmod", "u+rwx", "{}", ";"],
                       capture_output=True, timeout=300, check=False)
    subprocess.run(["rm", "-rf", "--", str(path)], capture_output=True, timeout=300, check=False)
