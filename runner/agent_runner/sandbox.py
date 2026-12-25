"""The protected area where a job runs commands (docs/tasks/T7_4_CONTRACT.md): bubblewrap without privileges, in a systemd
scope with a cap on memory and processes. Nothing of the machine is in it but what `Area` lists, and there is no network:
the ways out are the sockets of `gateway`, reached through `relay`.

The code that runs inside is treated as hostile, and so is what it leaves in the worktree: `clean` and `git_env` are for
the git commands the runner gives there afterwards.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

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
RELAY = Path(__file__).with_name("relay.py")


class SandboxError(RuntimeError):
    pass


def check() -> str | None:
    """Why the area cannot work on this machine, or None. It really opens one: a kernel or a container may forbid it."""
    if not Path(PYTHON).exists():
        return f"manca {PYTHON}"
    for program in ("bwrap", "systemd-run"):
        if shutil.which(program) is None:
            return f"manca il comando {program}"
    argv = _scope(SandboxConfig(), None) + ["bwrap", *_system(), "--", "/usr/bin/true"]
    done = subprocess.run(argv, capture_output=True, text=True, timeout=30, check=False)
    return None if done.returncode == 0 else (done.stderr.strip() or f"uscita {done.returncode}")[-300:]


def _scope(config: SandboxConfig, unit: str | None) -> list[str]:
    """The cap on memory and processes. The command keeps its process group: whoever starts it can stop it as before."""
    return ["systemd-run", "--user", "--scope", "--quiet", "--collect", *(["--unit", unit] if unit else []),
            "-p", f"MemoryMax={config.memory_mib}M", "-p", "MemorySwapMax=0", "-p", f"TasksMax={config.max_processes}",
            "-p", "KillSignal=SIGKILL", "--"]


def stop_scope(unit: str) -> None:
    """Come back when no process of the area is left. bubblewrap ends them all when it ends, but a moment later: what
    follows (git, the tests of another command) must not find somebody still writing."""
    subprocess.run(["systemctl", "--user", "stop", unit], capture_output=True, timeout=30, check=False)  # gone: not an error


def _system() -> list[str]:
    args = ["--unshare-all", "--die-with-parent", "--clearenv", "--hostname", "agent", "--ro-bind", "/usr", "/usr"]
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
    git_dir: Path  # the `.git` of the repository the worktree comes from
    cache: Path | None = None  # kept between the jobs of a repository; None: thrown away with the job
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
        shutil.copyfile(RELAY, self.run / "relay.py")
        (self.run / "gitconfig").write_text(repository_format(self.git_dir), encoding="utf-8")
        ids = f"{os.getuid()}:{os.getgid()}"
        (self.run / "passwd").write_text(f"agent:x:{ids}::{HOME}:/bin/bash\n", encoding="utf-8")
        (self.run / "group").write_text(f"agent:x:{os.getgid()}:\n", encoding="utf-8")
        (self.run / "hosts").write_text("127.0.0.1 localhost agent\n", encoding="utf-8")

    def remove(self) -> None:
        remove_tree(self.folder)

    def programs(self) -> str:
        """The PATH: the folders shown on purpose (each one, or its `bin`), then those of the system."""
        shown = [path / "bin" if (path / "bin").is_dir() else path for path in (*self.config.paths, *self.read_only)]
        return ":".join([*(str(path) for path in shown if path.is_dir()), PATH])

    def argv(self, command: list[str], unit: str | None = None) -> list[str]:
        """The command as it starts outside. It keeps stdin, stdout, stderr and the exit code."""
        args = _scope(self.config, unit) + ["bwrap", *_system()]
        for name in ("passwd", "group", "hosts"):
            args += ["--ro-bind", str(self.run / name), f"/etc/{name}"]
        args += ["--ro-bind", str(self.run), RUN, "--bind", str(self.home), HOME]
        if self.cache:
            args += ["--bind", str(self.cache), f"{HOME}/.cache"]
        for path in (*self.config.paths, *self.read_only):
            args += ["--ro-bind", str(path), str(path)]
        args += ["--ro-bind", str(self.git_dir), str(self.git_dir),
                 "--ro-bind", str(self.run / "gitconfig"), str(self.git_dir / "config")]
        if (self.git_dir / "modules").is_dir():  # the submodules have configurations of their own
            args += ["--tmpfs", str(self.git_dir / "modules")]
        # Last, so nothing covers it. Its `.git` is a mount of its own: it cannot be written, moved or replaced
        args += ["--bind", str(self.worktree), str(self.worktree),
                 "--ro-bind", str(self.worktree / ".git"), str(self.worktree / ".git"), "--chdir", str(self.worktree)]
        routes = []
        # Without a .gitignore the bytecode would end in the commit
        env = {"PATH": self.programs(), "HOME": HOME, "USER": "agent", "LANG": "C.UTF-8", "TERM": "dumb", "CI": "1",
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


# ── git, after a job ──────────────────────────────────────────────────────────

def repository_format(git_dir: Path) -> str:
    """The configuration of a repository without what is private or runs commands: only how its files are written."""
    done = subprocess.run(["git", "config", "--file", str(git_dir / "config"), "--list", "-z"],
                          capture_output=True, text=True, check=False)
    lines = ["[core]", "\tbare = false"]
    for entry in done.stdout.split("\0"):
        key, _, value = entry.partition("\n")
        if key in ("core.repositoryformatversion", "extensions.objectformat", "extensions.refstorage") and value.isalnum():
            section, _, name = key.partition(".")
            lines += [f"[{section}]", f"\t{name} = {value}"]
    return "\n".join(lines) + "\n"


def worktree_git_dir(worktree: Path) -> Path:
    """The folder of the worktree inside the repository's `.git`, read before anybody else can write there."""
    return Path((worktree / ".git").read_text(encoding="utf-8").removeprefix("gitdir:").strip())


def git_env(worktree: Path, git_dir: Path) -> dict[str, str]:
    """For the runner's git commands in a worktree a job has filled: they never look for a repository there, and never run
    a program a configuration names."""
    return {"GIT_DIR": str(git_dir), "GIT_WORK_TREE": str(worktree), "GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_KEY_0": "core.fsmonitor", "GIT_CONFIG_VALUE_0": "false",
            "GIT_CONFIG_KEY_1": "core.hooksPath", "GIT_CONFIG_VALUE_1": "/dev/null"}


def clean(worktree: Path) -> list[str]:
    """Remove the repositories a job left inside its worktree: git would enter them, with their configuration. Returns
    their paths."""
    found = []
    for folder, names, files in os.walk(worktree, followlinks=False):
        here = Path(folder)
        for name in [n for n in (*names, *files) if n.lower() == ".git" and (here != worktree or n != ".git")]:
            path = here / name
            found.append(str(path.relative_to(worktree)))
            if path.is_dir() and not path.is_symlink():
                remove_tree(path)
            else:
                path.unlink()
        names[:] = [n for n in names if n.lower() != ".git"]
    return found


def remove_tree(path: Path) -> None:
    """`rmtree` also for folders without the permission to be read or emptied. It never follows a link."""
    def retry(function, name, _) -> None:
        for target in (os.path.dirname(name), name):
            if not os.path.islink(target) and os.path.isdir(target):
                os.chmod(target, stat.S_IRWXU)
        if function in (os.open, os.scandir, os.lstat):
            shutil.rmtree(name, ignore_errors=True)
        else:
            function(name)

    if path.is_symlink() or not path.exists():
        return
    shutil.rmtree(path, onerror=retry)
