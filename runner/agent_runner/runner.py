"""Job execution: queue, caps, worktrees, the wrapper process, notes, cancel, diff and tests."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import signal
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import base, gitops, harvest, models, sandbox
from .config import Config
from .repos import ManifestError, declared_branch
from .store import Store, now
from .workplace import Workplace, disk_is_full, leftovers

log = logging.getLogger("agent_runner")

REPORT_CAP = 100 * 1024
TEST_TAIL = 8 * 1024
OUTPUT_LINE_CAP = 4000
OUTPUT_EVENTS_CAP = 5000
REFUSALS_CAP = 50
STDOUT_CAP = 4 * 1024 * 1024
SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
DISK_FLOOR_MIB = 1024  # under this the job stops: a full disk would stop everything else on the machine
DISK_SECONDS = 5.0
DISK_FULL = "il disco della macchina è quasi pieno"
NOTE_PREFIX = "Nota dell'utente arrivata durante il lavoro: "
RESTART_REASON = "interrotto dal riavvio"
REMOVED_REASON = "la CLI {cli} non è più nella configurazione del runner"
# "Error: Not signed in", "[error] ...", "fatal: ...": the line that explains a failure, among those of the output
ERROR_LINE = re.compile(r"\s*\W{0,2}(error|errore|fatal)\b\W", re.IGNORECASE)
REASON_CAP = 300


@dataclass
class Invocation:
    number: int
    kind: str  # brief | note
    resume: str | None
    exit_code: int | None = None
    interrupted_for_note: bool = False
    timed_out: bool = False
    report: str = ""
    session_id: str | None = None
    usage: dict | None = None
    seconds: float = 0.0


@dataclass
class Run:
    """A job that holds a slot: in memory while it works."""

    job_id: str
    cli: str
    task: asyncio.Task | None = None
    proc: asyncio.subprocess.Process | None = None
    proc_kind: str = ""  # wrapper | tests | git
    phase: str = "starting"  # starting | running | finishing
    cancel_requested: bool = False
    note_interrupt: bool = False
    session_id: str | None = None
    output_events: int = 0
    complaint: str = ""  # what the CLI last said was wrong, for the reason of a failure
    stoppers: set[asyncio.Task] = field(default_factory=set)
    place: Workplace | None = None
    disk_full: bool = False
    refusals: int = 0


def consumption(said: object, depth: int = 2) -> dict | None:
    """What a CLI says it has used: names, numbers and short texts, two levels deep. A program could write anything there."""
    if not isinstance(said, dict):
        return None
    kept: dict = {}
    for key, value in list(said.items())[:40]:
        if isinstance(value, dict):
            value = consumption(value, depth - 1) if depth > 1 else None
        if isinstance(value, int | float | dict) or (isinstance(value, str) and len(value) <= 100):
            kept[str(key)[:60]] = value
    return kept or None


def killpg(pid: int, sig: int) -> None:
    try:
        os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


async def _exited(proc: asyncio.subprocess.Process, seconds: float) -> bool:
    try:
        await asyncio.wait_for(proc.wait(), seconds)
    except TimeoutError:
        return False
    return True


async def stop_process(proc: asyncio.subprocess.Process, grace: float) -> None:
    """SIGINT to the process group, SIGTERM after `grace` seconds, SIGKILL after as many more."""
    for sig in (signal.SIGINT, signal.SIGTERM):
        if proc.returncode is not None:
            return
        killpg(proc.pid, sig)
        if await _exited(proc, grace):
            return
    killpg(proc.pid, signal.SIGKILL)
    await proc.wait()


class Runner:
    def __init__(self, config: Config, store: Store, timeout_grace: float = 60.0,
                 workplace: type[Workplace] = Workplace) -> None:
        self.config = config
        self.workplace = workplace
        self.store = store
        self.timeout_grace = timeout_grace
        self.runs: dict[str, Run] = {}
        self.repo_locks: dict[Path, asyncio.Lock] = {}
        self.closing = False
        self.projects_pulled_at = float("-inf")  # when the projects repository was last brought up to date

    # ── lifecycle ─────────────────────────────────────────────────────────────

    async def start(self) -> None:
        """After a restart: jobs that were working have lost their process; queued jobs start again, except those
        of a CLI that is no longer configured."""
        await asyncio.to_thread(leftovers, self.config)
        for job in self.store.by_status("working"):
            self.store.update(job["id"], status="failed", reason=RESTART_REASON, finished_at=now())
            self.store.add_event(job["id"], "status", {"status": "failed", "reason": RESTART_REASON})
            try:
                await gitops.remove_worktree(self.repo_path(job), self.worktree(job["id"]))
            except OSError:
                log.warning("worktree di %s non rimossa", job["id"])
        for job in self.store.by_status("submitted"):
            if job["cli"] not in self.config.clis:  # the configuration is read only at start
                self._finish(job["id"], "failed", REMOVED_REASON.format(cli=job["cli"]), None)
        self.schedule()

    async def shutdown(self) -> None:
        """Stop every process without touching the job state: the next start marks those jobs failed."""
        self.closing = True
        runs = list(self.runs.values())
        for run in runs:
            if run.proc and run.proc.returncode is None:
                killpg(run.proc.pid, signal.SIGTERM)
        for run in runs:
            if run.proc and run.proc.returncode is None and not await _exited(run.proc, 2):
                killpg(run.proc.pid, signal.SIGKILL)
            if run.task:
                run.task.cancel()
        await asyncio.gather(*(run.task for run in runs if run.task), return_exceptions=True)

    # ── helpers ───────────────────────────────────────────────────────────────

    def repo_path(self, job: dict) -> Path:
        return (self.config.workspace_root / job["repo"]).resolve()

    def worktree(self, job_id: str) -> Path:
        return self.config.runs_dir / job_id

    def lock(self, repo: Path) -> asyncio.Lock:
        return self.repo_locks.setdefault(repo, asyncio.Lock())

    def under_work(self, repo: Path) -> bool:
        work = (self.config.workspace_root / "work").resolve()
        return repo == work or work in repo.parents

    def declared_branch(self, repo: Path) -> str | None:
        try:
            return declared_branch(self.config.workspace_root, repo, self.config.allow_work)
        except ManifestError as err:
            log.warning("%s", err)
            return None

    def event(self, job_id: str, kind: str, data: dict | None = None) -> None:
        self.store.add_event(job_id, kind, data)

    # ── queue ─────────────────────────────────────────────────────────────────

    def schedule(self) -> None:
        """Start queued jobs, oldest first, while the caps allow. A CLI at its cap does not block another CLI."""
        if self.closing:
            return
        for job in self.store.by_status("submitted"):
            if len(self.runs) >= self.config.max_parallel_total:
                return
            same_cli = sum(1 for run in self.runs.values() if run.cli == job["cli"])
            if same_cli >= self.config.max_parallel_per_cli:
                continue
            run = Run(job_id=job["id"], cli=job["cli"])
            self.runs[job["id"]] = run
            self.store.update(job["id"], status="working", started_at=now())
            self.event(job["id"], "status", {"status": "working"})
            run.task = asyncio.create_task(self._job(run), name=f"job-{job['id']}")

    # ── requests from the API ─────────────────────────────────────────────────

    def cancel(self, job: dict) -> str:
        if job["status"] == "submitted":
            reason = "annullato prima dell'avvio"
            self.store.update(job["id"], status="canceled", reason=reason, finished_at=now())
            self.event(job["id"], "status", {"status": "canceled", "reason": reason})
            return "canceled"
        run = self.runs.get(job["id"])
        if run is None:  # the runner is shutting down
            return job["status"]
        if not run.cancel_requested:
            run.cancel_requested = True
            self.event(job["id"], "cancel", {})
            self._stop(run)
        return "working"

    def note(self, job: dict, text: str) -> tuple[int, str]:
        """Store a note. A running session of a CLI that can resume is stopped and resumed with the note;
        everything else waits for the current invocation to end."""
        note_id = self.store.add_note(job["id"], text)
        run = self.runs.get(job["id"])
        mode = "queued"
        if (
            run is not None
            and self.config.clis[job["cli"]].resume
            and run.session_id
            and run.proc_kind == "wrapper"
            and run.proc is not None
            and run.proc.returncode is None
            and not run.note_interrupt
            and not run.cancel_requested
        ):
            mode = "interrupt"
            run.note_interrupt = True
            self._stop(run)
        self.event(job["id"], "note", {"note_id": note_id, "text": text, "mode": mode})
        return note_id, mode

    def finishing(self, job_id: str) -> bool:
        run = self.runs.get(job_id)
        return run is not None and run.phase == "finishing"

    def _stop(self, run: Run) -> None:
        proc = run.proc
        if proc is None or proc.returncode is not None or run.proc_kind == "git":  # git ends by itself: it saves the work
            return
        task = asyncio.create_task(stop_process(proc, self.config.stop_grace_seconds))
        run.stoppers.add(task)
        task.add_done_callback(run.stoppers.discard)

    # ── a job ─────────────────────────────────────────────────────────────────

    async def _job(self, run: Run) -> None:
        job_id = run.job_id
        try:
            await self._execute(run)
        except asyncio.CancelledError:
            raise
        except Exception as err:  # a failure of the runner itself must not leave the job working
            log.exception("job %s", job_id)
            self.store.update(job_id, status="failed", reason=f"errore del runner: {err}", finished_at=now())
            self.event(job_id, "status", {"status": "failed", "reason": str(err)})
            job = self.store.get(job_id)
            try:
                if job:
                    await gitops.remove_worktree(self.repo_path(job), self.worktree(job_id))
            except Exception:
                log.exception("worktree di %s non rimossa", job_id)
        finally:
            self.runs.pop(job_id, None)
            self.schedule()

    async def _execute(self, run: Run) -> None:
        job = self.store.get(run.job_id)
        assert job is not None
        job_id, repo, worktree = job["id"], self.repo_path(job), self.worktree(job["id"])
        loop = asyncio.get_running_loop()
        started = loop.time()
        deadline = started + job["minutes"] * 60

        async with self.lock(repo):
            fetch_error = await base.update(repo)
            fetched = fetch_error is None
            self.store.update(job_id, fetched=fetched, fetch_error=fetch_error)
            if not fetched:
                self.event(job_id, "fetch_failed", {"reason": fetch_error})
            start = await base.choose(repo, job["base_ref"], self.declared_branch(repo), fetched)
            if start is not None:
                await gitops.add_worktree(repo, worktree, job["branch"], start.sha)
        if start is None:
            self._finish(job_id, "failed", f"base_ref non trovato: {job['base_ref'] or 'HEAD'}", None)
            return
        base_sha = start.sha
        found = {"base_sha": start.sha, "base_used": start.ref, "base_date": start.date, "left_out": start.left_out}
        self.store.update(job_id, **found)
        self.event(job_id, "worktree", {"path": str(worktree), "branch": job["branch"], **found,
                                        "fetched": fetched, "fetch_error": fetch_error})

        model = None
        if self.config.clis[job["cli"]].local:
            assert self.config.model  # a CLI with `local` wants `[model]`
            # Once per job: the notes that resume it find the same model, whatever the server loads meanwhile
            model = await models.choose(self.config.model, job["model"])
            self.store.update(job_id, model=model.name)
        run.place = self.workplace(self.config, job, worktree, sandbox.read_git_file(worktree),
                                   lambda line: self._refusal(run, line), model)
        guard = asyncio.create_task(self._guard_disk(run))
        try:
            await run.place.open()
            await self._warm(run)
            await self._work(run, job, worktree, base_sha, started, deadline)
        finally:
            guard.cancel()
            await run.place.close()

    async def _warm(self, run: Run) -> None:
        """Wait for the model, unless the job is stopped meanwhile."""
        assert run.place
        waiting = asyncio.create_task(run.place.warm())
        while not waiting.done() and not run.cancel_requested and not run.disk_full:
            await asyncio.wait({waiting}, timeout=0.5)
        waiting.cancel()
        await asyncio.gather(waiting, return_exceptions=True)

    async def _guard_disk(self, run: Run) -> None:
        while True:
            await asyncio.sleep(DISK_SECONDS)
            if disk_is_full(self.config, DISK_FLOOR_MIB):
                run.disk_full = True
                self._stop(run)

    async def _work(self, run: Run, job: dict, worktree: Path, base_sha: str, started: float, deadline: float) -> None:
        """The invocations of the CLI, then the commit, the tests and the final state."""
        job_id, repo, spec = job["id"], self.repo_path(job), self.config.clis[job["cli"]]
        loop = asyncio.get_running_loop()
        run.phase = "running"
        invocations: list[Invocation] = []
        failure: str | None = None
        prompt, kind, resume = job["brief"], "brief", None
        early = self.store.pending_notes(job_id)
        if early:  # notes sent while the job was queued join the brief
            self.store.mark_delivered([note["id"] for note in early])
            prompt += "\n\n" + "\n\n".join("Nota dell'utente: " + note["text"] for note in early)

        if spec.resume and not run.session_id:
            # L'id della sessione si sceglie prima: una nota può interrompere anche la prima esecuzione
            run.session_id = str(uuid.uuid4())
            self.store.update(job_id, session_id=run.session_id)
        new_session = run.session_id if spec.resume else None

        while not run.cancel_requested:
            remaining = deadline - loop.time()
            if remaining <= 0:
                failure = f"tempo massimo superato ({job['minutes']} minuti)"
                break
            inv = await self._invoke(run, job, worktree, prompt, kind, resume, remaining, len(invocations) + 1,
                                     new_session=new_session if not invocations else None)
            invocations.append(inv)
            if inv.session_id:
                run.session_id = inv.session_id
                self.store.update(job_id, session_id=inv.session_id)
            if run.cancel_requested:
                break
            if run.disk_full:
                failure = DISK_FULL
                break
            if inv.timed_out:
                failure = f"tempo massimo superato ({job['minutes']} minuti)"
                break
            if inv.exit_code != 0 and not inv.interrupted_for_note:
                failure = f"il wrapper {job['cli']} è uscito con codice {inv.exit_code}"
                if run.complaint:
                    failure = f"{failure}: {run.complaint}"
                break
            pending = self.store.pending_notes(job_id)
            if not pending:
                break
            self.store.mark_delivered([note["id"] for note in pending])
            texts = [note["text"] for note in pending]
            kind = "note"
            if spec.resume and run.session_id:
                prompt, resume = "\n\n".join(texts), run.session_id
            else:
                prompt = "\n\n".join(NOTE_PREFIX + text for text in texts)
                prompt += "\n\nIl compito originale, già in corso in questa cartella:\n" + job["brief"]
                resume = None
        run.phase = "finishing"

        changes = await self._changes(run, job, worktree, base_sha)
        tests = None
        if job["test_command"] and not run.cancel_requested and not run.disk_full and not changes.refused:
            tests = await self._tests(run, job, worktree)  # after the commit: the files they create stay out of it
        if run.disk_full:
            failure = failure or DISK_FULL
        async with self.lock(repo):
            await gitops.remove_worktree(repo, worktree)

        last_report = next((inv.report for inv in reversed(invocations) if inv.report), "")
        result = {
            "report": last_report,
            "session_id": run.session_id,
            "diff_stat": changes.stat,
            "patch": changes.patch,
            "patch_truncated": changes.patch_truncated,
            "changed_paths": changes.paths,
            "tests": tests,
            "commit": changes.commit,
            "seconds": round(loop.time() - started, 1),
            "invocations": [inv.__dict__ for inv in invocations],
        }
        if run.cancel_requested:
            self._finish(job_id, "canceled", "annullato", result)
        elif changes.refused:
            self._finish(job_id, "failed", changes.refused, result)
        elif failure:
            self._finish(job_id, "failed", failure, result)
        else:
            self._finish(job_id, "completed", None, result)

    async def _changes(self, run: Run, job: dict, worktree: Path, base_sha: str) -> harvest.Harvest:
        """What the job has changed, committed on its branch by git in an area of its own, and checked here."""
        assert run.place
        folder = run.place.folder
        folder.mkdir(parents=True, exist_ok=True)
        pack = folder / "pack"
        try:
            proc = await self._start(run, "git", run.place.collect(base_sha, f"agent-runner: job {job['id']} ({job['cli']})"),
                                     cwd=worktree, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                     stderr=asyncio.subprocess.DEVNULL)
            try:
                async with asyncio.timeout(harvest.COLLECT_SECONDS):
                    said = await harvest.receive(proc, pack)
                    if await proc.wait() != 0:
                        raise harvest.Unreadable("git non è riuscito a leggere le modifiche")
            except TimeoutError:
                raise harvest.Unreadable(f"git non ha finito di leggere le modifiche in {harvest.COLLECT_SECONDS:g} s") from None
            finally:
                killpg(proc.pid, signal.SIGKILL)
                await proc.wait()
                run.proc, run.proc_kind = None, ""
                await run.place.settle()
            for text, found in (("tolto il repository annidato", said["removed"]), ("git non ha letto", said["skipped"])):
                for name in found:
                    self.event(job["id"], "output", {"line": f"[runner: {text} {name[:300]}]"})
            if said["commit"] is None:
                return harvest.Harvest()
            repo = self.repo_path(job)
            objects = sandbox.repository_of(sandbox.read_git_file(worktree)) / "objects"
            return await harvest.accept(repo, objects, pack, folder / "incoming", said["commit"], base_sha, job["branch"])
        except (harvest.Unreadable, sandbox.SandboxError) as err:
            return harvest.Harvest(refused=str(err))

    async def _start(self, run: Run, kind: str, command: list[str], **options: object) -> asyncio.subprocess.Process:
        """Start a command of the job in a process group of its own. A stop asked while it was starting reaches it."""
        proc = await asyncio.create_subprocess_exec(*command, start_new_session=True, **options)  # type: ignore[arg-type]
        run.proc, run.proc_kind = proc, kind
        if run.cancel_requested or run.disk_full:
            self._stop(run)
        return proc

    def _finish(self, job_id: str, status: str, reason: str | None, result: dict | None) -> None:
        self.store.update(job_id, status=status, reason=reason, result=result, finished_at=now())
        self.event(job_id, "status", {"status": status, "reason": reason})

    def _command(self, job: dict, worktree: Path, resume: str | None, minutes: int,
                 new_session: str | None = None) -> list[str]:
        """The argv that starts the job's wrapper in its worktree. The only place that builds it."""
        spec = self.config.clis[job["cli"]]
        command = [str(spec.wrapper), "--dir", str(worktree), "--timeout", f"{minutes}m"]
        if spec.output == "json":
            command.append("--json")
        if spec.resume:
            if resume:
                command += ["--resume", resume]
            elif new_session:
                command += ["--session-id", new_session]
        # only reachable when the repo is in allow_work; a sandboxed wrapper does not know the option
        if self.under_work(self.repo_path(job)) and not spec.sandbox:
            command.append("--allow-work")
        return command + ["-"]  # the prompt goes on stdin

    async def _invoke(
        self, run: Run, job: dict, worktree: Path, prompt: str, kind: str, resume: str | None,
        remaining: float, number: int, new_session: str | None = None,
    ) -> Invocation:
        inv = Invocation(number=number, kind=kind, resume=resume)
        run.complaint = ""
        minutes = max(1, math.ceil(remaining / 60))
        assert run.place
        command = run.place.wrapper(self._command(job, worktree, resume, minutes, new_session))
        self.event(job["id"], "invocation", {"number": number, "kind": kind, "resume": resume, "minutes": minutes})
        loop = asyncio.get_running_loop()
        began = loop.time()
        proc = await self._start(run, "wrapper", command, cwd=worktree, stdin=asyncio.subprocess.PIPE,
                                 stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            assert proc.stdin and proc.stdout and proc.stderr
            out_task = asyncio.create_task(self._read_stdout(proc.stdout))
            err_task = asyncio.create_task(self._pump_stderr(run, proc.stderr))
            try:
                proc.stdin.write(prompt.encode())
                await proc.stdin.drain()
                proc.stdin.close()
            except (BrokenPipeError, ConnectionResetError):
                pass
            if not await _exited(proc, remaining + self.timeout_grace):
                inv.timed_out = True
                await stop_process(proc, self.config.stop_grace_seconds)
            killpg(proc.pid, signal.SIGKILL)  # whatever the wrapper left behind in its group
            stdout = (await out_task).decode(errors="replace")
            inv.usage = await err_task
            await run.place.settle()
        except asyncio.CancelledError:
            killpg(proc.pid, signal.SIGKILL)
            raise
        finally:
            run.proc, run.proc_kind = None, ""
        inv.exit_code = proc.returncode
        inv.interrupted_for_note = run.note_interrupt
        run.note_interrupt = False
        inv.seconds = round(loop.time() - began, 1)
        inv.report, inv.session_id, usage = self._parse_output(self.config.clis[job["cli"]].output, stdout)
        inv.usage = usage or inv.usage
        self.event(job["id"], "invocation_end", {
            "number": number, "exit_code": inv.exit_code, "interrupted_for_note": inv.interrupted_for_note,
            "timed_out": inv.timed_out, "seconds": inv.seconds,
        })
        return inv

    @staticmethod
    def _parse_output(output: str, stdout: str) -> tuple[str, str | None, dict | None]:
        report = stdout.strip()
        if output != "json" or not report:
            return report[:REPORT_CAP], None, None
        try:
            data = json.loads(report)
        except (json.JSONDecodeError, RecursionError):
            return report[:REPORT_CAP], None, None
        if not isinstance(data, dict):
            return report[:REPORT_CAP], None, None
        text = data.get("result") if isinstance(data.get("result"), str) else report
        session = data.get("session_id")
        if not isinstance(session, str) or not SESSION_ID.fullmatch(session):
            session = None
        used = {key: data[key] for key in ("usage", "total_cost_usd", "duration_ms", "num_turns") if key in data}
        return text[:REPORT_CAP], session, consumption(used)

    @staticmethod
    async def _read_stdout(stream: asyncio.StreamReader) -> bytes:
        """All of it is read, or the command would stop; what passes the cap is dropped."""
        kept = bytearray()
        while chunk := await stream.read(65536):
            kept += chunk[:STDOUT_CAP - len(kept)]
        return bytes(kept)

    async def _pump_stderr(self, run: Run, stream: asyncio.StreamReader) -> dict | None:
        """Every stderr line of the wrapper becomes an `output` event. Returns the usage Grok reports there."""
        usage = None
        rest = b""
        while chunk := await stream.read(65536):
            *lines, rest = (rest + chunk).split(b"\n")
            if len(rest) > 65536:  # a line without an end: it is not one
                lines, rest = [*lines, rest], b""
            for line in lines:
                usage = self._stderr_line(run, line) or usage
        if rest:
            usage = self._stderr_line(run, rest) or usage
        return usage

    def _stderr_line(self, run: Run, line: bytes) -> dict | None:
        text = line[:OUTPUT_LINE_CAP].decode(errors="replace")
        if ERROR_LINE.match(text):  # cut first: the search for credentials is slow on a long line
            run.complaint = gitops.strip_credentials(" ".join(text[:1000].split()))[:REASON_CAP]
        self._output(run, text)
        if text.startswith("GROK_USAGE "):
            try:
                return consumption(json.loads(text.removeprefix("GROK_USAGE ")))
            except (json.JSONDecodeError, RecursionError):
                pass
        return None

    def _refusal(self, run: Run, text: str) -> None:
        """A request the area has refused: a few are enough, and must not take the place of the output."""
        run.refusals += 1
        if run.refusals <= REFUSALS_CAP:
            self.event(run.job_id, "output", {"line": text[:OUTPUT_LINE_CAP]})

    def _output(self, run: Run, text: str) -> None:
        run.output_events += 1
        if run.output_events <= OUTPUT_EVENTS_CAP:
            self.event(run.job_id, "output", {"line": text[:OUTPUT_LINE_CAP]})
        elif run.output_events == OUTPUT_EVENTS_CAP + 1:
            self.event(run.job_id, "output", {"line": "[runner: altre righe di output non registrate]"})

    async def _tests(self, run: Run, job: dict, worktree: Path) -> dict:
        """The configured test command, as argv in the worktree: no shell, with a timeout."""
        command = job["test_command"]  # what was asked for: it is what the events and the result report
        self.event(run.job_id, "tests", {"command": command})
        assert run.place
        try:
            proc = await self._start(run, "tests", run.place.tests(list(command)), cwd=worktree, stdin=asyncio.subprocess.DEVNULL,
                                     stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        except (OSError, sandbox.SandboxError) as err:
            return {"command": command, "exit_code": None, "timed_out": False, "output_tail": f"non avviato: {err}"}
        tail = bytearray()

        async def read() -> None:
            assert proc.stdout
            while chunk := await proc.stdout.read(65536):
                tail.extend(chunk)
                del tail[:-TEST_TAIL]

        reader = asyncio.create_task(read())
        try:
            timed_out = not await _exited(proc, self.config.test_timeout_seconds)
            if timed_out:
                await stop_process(proc, self.config.stop_grace_seconds)
            killpg(proc.pid, signal.SIGKILL)
            await run.place.settle()
            await reader
        except asyncio.CancelledError:
            killpg(proc.pid, signal.SIGKILL)
            raise
        finally:
            run.proc, run.proc_kind = None, ""
        result = {
            "command": command, "exit_code": proc.returncode, "timed_out": timed_out,
            "output_tail": tail.decode(errors="replace"),
        }
        self.event(run.job_id, "tests_end", {"exit_code": proc.returncode, "timed_out": timed_out})
        return result
